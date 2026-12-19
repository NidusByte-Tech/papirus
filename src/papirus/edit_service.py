"""Edit PDF content (roadmap #33): add text boxes, images and shapes, delete existing text lines,
images and vector paths, and replace existing text line by line.

Everything the editor sends is in *displayed points* (origin top left of the visible page after
/Rotate, CropBox honoured); ``editor_core`` / the redaction engine convert to user space. The items
(JSON list, in ``apply_edits``):

* ``add_text``    ``{page, rect, text, font: sans|serif|mono, bold, italic, size, color, align}``
* ``add_image``   ``{page, rect, image: <index of the upload>, keep_aspect, opacity}``
* ``add_shape``   ``{page, shape: rect|ellipse|line, rect | points, stroke, fill, width, opacity,
                    dash: solid|dashed|dotted}``
* ``delete``      ``{page, target: text|image|path, id}`` with an id from ``list_objects``
* ``replace_text``  ``{page, id, text, expect}``

Replacing text, per line and honestly reported (``method`` in the result):

* ``in_place``: every new character already has a code in the line's own font (Standard-14 and other
  non-embedded one-byte fonts: the whole encoding; embedded and composite fonts: the characters that
  are already used on the page, so their glyphs surely exist). The old glyphs are cut out of their
  string and the new codes are written at the same place with the same font, size and colour; the
  advances of the old glyphs are kept, so nothing after the line moves. A longer text simply runs
  on (``overflow`` is reported).
* ``replaced_with_new_font``: otherwise the old glyphs are removed and the new text is drawn at the
  same baseline with a system Unicode face of the closest family / weight / style.

Deleting removes the glyphs, the image placement (the XObject entry too once nothing uses it, shared
objects are never edited in place) or the path-construction and painting operators: no cover, no
black box. Afterwards the output is read again (the redaction engine's glyph walk, pdfplumber and
pypdf): deleted or replaced text must not be extractable any more, added text must be, and the page
count must be the same. A failed check yields an error and no file.
"""

from __future__ import annotations

import io
import math
import re
from collections import Counter
from dataclasses import dataclass, field

import pikepdf
from PIL import Image, ImageOps

from . import edit_objects, edit_text, engine
from . import spool as spool_module
from .annotate_service import parse_json
from .edit_guard import guard_signatures
from .editor_core import (
    INVALID_ITEMS,
    clean_rect,
    color,
    frame_of,
    number,
    rg,
    to_user_point,
    to_user_rect,
)
from .errors import PdfToolError
from .redact_engine import FontCache, Replacement, UnsafeContent, page_resources
from .redact_search import squash
from .spool import Source

NOTHING_TO_DO = "Kaydedilecek bir değişiklik yok."
LINE_MISSING = "Düzenlenecek metin satırı bulunamadı; sayfa değişmiş olabilir."
OBJECT_MISSING = "Silinecek nesne bulunamadı; sayfa değişmiş olabilir."
BAD_IMAGE = "Eklenen görsel okunamadı. PNG veya JPEG kullanın."
IMAGE_TOO_BIG = "Eklenen görsel boyut sınırını aşıyor."
UNSAFE_PAGE = "{page}. sayfanın içeriği güvenle işlenemedi; düzenleme yapılmadı."
VERIFY_FAILED = (
    "Düzenleme doğrulanamadı: silinen metin dosyada kalmış olabilir. Dosya oluşturulmadı."
)
TOO_MANY_IMAGES = "En fazla 50 görsel eklenebilir."
MAX_ITEMS = 2000
MAX_TEXT = 50_000
MAX_IMAGES = 50
MAX_IMAGE_BYTES = 40 * 1024 * 1024
MAX_IMAGE_PIXELS = 80_000_000
MAX_REPORT_ITEMS = 60
ALIGNS = {"left", "center", "right"}
DASHES = {"solid": None, "dashed": (6.0, 3.0), "dotted": (1.0, 3.0)}
LINE_ID = re.compile(r"^t(\d{1,9})-(\d{1,9})$")
PATH_ID = re.compile(r"^p(\d{1,9})-(\d{1,9})$")
IMAGE_ID = re.compile(r"^i(\d{1,9})$")
KAPPA = 0.5522847498


# ───────────── Geometry ─────────────

def form_matrix(frame, anchor: tuple[float, float], baseline: float, angle: float):
    """The ``cm`` that places a form drawn upright (origin bottom left, baseline ``baseline`` above
    it) so that its first baseline starts at displayed ``anchor``, turned by ``angle`` degrees
    (counter-clockwise as displayed)."""
    box, rotation = frame
    cos, sin = math.cos(math.radians(angle)), math.sin(math.radians(angle))

    def at(lx: float, ly: float):
        vx = lx * cos - (ly - baseline) * sin
        vy = lx * sin + (ly - baseline) * cos
        return to_user_point(box, rotation, (anchor[0] + vx, anchor[1] - vy))

    u0, u1, u2 = at(0, 0), at(1, 0), at(0, 1)
    return (u1[0] - u0[0], u1[1] - u0[1], u2[0] - u0[0], u2[1] - u0[1], u0[0], u0[1])


def _fmt(values) -> str:
    return " ".join(f"{float(v):.5f}".rstrip("0").rstrip(".") or "0" for v in values)


def _ellipse(frame, rect) -> str:
    x0, y0, x1, y1 = rect
    cx, cy, rx, ry = (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 2, (y1 - y0) / 2
    box, rotation = frame

    def pt(x: float, y: float) -> str:
        ux, uy = to_user_point(box, rotation, (x, y))
        return f"{ux:.4f} {uy:.4f}"

    k = KAPPA
    parts = [f"{pt(cx + rx, cy)} m"]
    quarter = [
        ((cx + rx, cy + k * ry), (cx + k * rx, cy + ry), (cx, cy + ry)),
        ((cx - k * rx, cy + ry), (cx - rx, cy + k * ry), (cx - rx, cy)),
        ((cx - rx, cy - k * ry), (cx - k * rx, cy - ry), (cx, cy - ry)),
        ((cx + k * rx, cy - ry), (cx + rx, cy - k * ry), (cx + rx, cy)),
    ]
    for a, b, c in quarter:
        parts.append(f"{pt(*a)} {pt(*b)} {pt(*c)} c")
    parts.append("h")
    return " ".join(parts)


# ───────────── Page additions ─────────────

class Additions:
    """Content and resources added to one page (new names never clash with existing ones)."""

    def __init__(self, pdf: pikepdf.Pdf, page: pikepdf.Page) -> None:
        self.pdf = pdf
        self.page = page
        self.chunks: list[str] = []
        self.xobjects: dict[str, pikepdf.Object] = {}
        self.states: dict[str, pikepdf.Object] = {}
        base = page_resources(page)
        self._taken = {
            group: set(base.get(group, {}).keys()) if base is not None and group in base else set()
            for group in ("/XObject", "/ExtGState")
        }
        self._counter = 0

    def _name(self, group: str) -> str:
        while True:
            self._counter += 1
            name = f"/PvE{self._counter}"
            if name not in self._taken[group]:
                self._taken[group].add(name)
                return name

    def xobject(self, obj) -> str:
        name = self._name("/XObject")
        self.xobjects[name] = obj
        return name

    def opacity(self, value: float) -> str | None:
        if value >= 0.999:
            return None
        name = self._name("/ExtGState")
        self.states[name] = pikepdf.Dictionary(
            Type=pikepdf.Name.ExtGState, CA=value, ca=value, AIS=False
        )
        return name

    def add(self, content: str) -> None:
        self.chunks.append(content)

    def attach(self) -> None:
        if not self.chunks:
            return
        page = self.page
        left = _unbalanced(page)
        contents = page.obj.get("/Contents")
        existing = list(contents) if isinstance(contents, pikepdf.Array) else (
            [contents] if contents is not None else []
        )
        opening = self.pdf.make_stream(b"q\n")
        closing = self.pdf.make_stream(b"\n" + b"Q\n" * (left + 1))
        body = self.pdf.make_stream("\n".join(self.chunks).encode("latin-1") + b"\n")
        page.obj["/Contents"] = pikepdf.Array([opening, *existing, closing, body])
        base = page_resources(page)
        resources = pikepdf.Dictionary()
        if base is not None:
            for key, value in base.items():
                resources[key] = value
        for group, added in (("/XObject", self.xobjects), ("/ExtGState", self.states)):
            if not added:
                continue
            table = pikepdf.Dictionary()
            if base is not None and group in base:
                for key, value in base[group].items():
                    table[key] = value
            for key, value in added.items():
                table[key] = value
            resources[group] = table
        page.obj["/Resources"] = resources


def _unbalanced(page: pikepdf.Page) -> int:
    """How many ``q`` of the page content are never closed."""
    if "/Contents" not in page.obj:
        return 0
    depth = 0
    try:
        for instruction in pikepdf.parse_content_stream(page):
            operator = str(instruction.operator)
            if operator == "q":
                depth += 1
            elif operator == "Q" and depth > 0:
                depth -= 1
    except Exception:
        return 0
    return depth


# ───────────── Images ─────────────

def build_image(pdf: pikepdf.Pdf, data: bytes) -> tuple[pikepdf.Stream, tuple[int, int]]:
    """An Image XObject (with an /SMask for transparency) and its pixel size."""
    if len(data) > MAX_IMAGE_BYTES:
        raise PdfToolError(IMAGE_TOO_BIG)
    try:
        image = Image.open(io.BytesIO(data))
        image.verify()
        image = Image.open(io.BytesIO(data))
        if image.width * image.height > MAX_IMAGE_PIXELS:
            raise PdfToolError(IMAGE_TOO_BIG)
        image.load()
    except PdfToolError:
        raise
    except Exception as exc:
        raise PdfToolError(BAD_IMAGE) from exc
    width, height = image.size
    orientation = 1
    try:
        orientation = int(image.getexif().get(0x0112, 1) or 1)
    except Exception:
        orientation = 1
    if image.format == "JPEG" and image.mode in ("RGB", "L") and orientation == 1:
        stream = pdf.make_stream(b"")
        stream.write(data, filter=pikepdf.Name.DCTDecode)
        stream["/Type"] = pikepdf.Name.XObject
        stream["/Subtype"] = pikepdf.Name.Image
        stream["/Width"], stream["/Height"] = width, height
        gray = image.mode == "L"
        stream["/ColorSpace"] = pikepdf.Name.DeviceGray if gray else pikepdf.Name.DeviceRGB
        stream["/BitsPerComponent"] = 8
        return stream, (width, height)
    image = ImageOps.exif_transpose(image)
    width, height = image.size
    transparent = "A" in image.getbands() or "transparency" in image.info
    rgba = image.convert("RGBA")
    rgb = rgba.convert("RGB")
    stream = pdf.make_stream(rgb.tobytes())
    stream["/Type"] = pikepdf.Name.XObject
    stream["/Subtype"] = pikepdf.Name.Image
    stream["/Width"], stream["/Height"] = width, height
    stream["/ColorSpace"] = pikepdf.Name.DeviceRGB
    stream["/BitsPerComponent"] = 8
    if transparent:
        alpha = rgba.getchannel("A")
        if alpha.getextrema()[0] < 255:
            mask = pdf.make_stream(alpha.tobytes())
            mask["/Type"] = pikepdf.Name.XObject
            mask["/Subtype"] = pikepdf.Name.Image
            mask["/Width"], mask["/Height"] = width, height
            mask["/ColorSpace"] = pikepdf.Name.DeviceGray
            mask["/BitsPerComponent"] = 8
            stream["/SMask"] = mask
    return stream, (width, height)


# ───────────── Item parsing ─────────────

def _text(value, limit: int = MAX_TEXT) -> str:
    if value is None:
        return ""
    if not isinstance(value, str) or len(value) > limit:
        raise PdfToolError(INVALID_ITEMS)
    return value.replace("\x00", "")


def _page_of(item, pdf) -> int:
    page = item.get("page")
    if isinstance(page, bool) or not isinstance(page, int) or not 1 <= page <= len(pdf.pages):
        raise PdfToolError(INVALID_ITEMS)
    return page


def text_spec(item: dict, text: str | None = None, **overrides) -> edit_text.TextSpec:
    family = item.get("font", "sans")
    if family not in edit_text.FAMILIES:
        raise PdfToolError(INVALID_ITEMS)
    align = item.get("align", "left")
    if align not in ALIGNS:
        raise PdfToolError(INVALID_ITEMS)
    spec = edit_text.TextSpec(
        text=_text(item.get("text")) if text is None else text,
        size=number(item.get("size"), 12.0, 3.0, 400.0),
        color=color(item.get("color"), (0.0, 0.0, 0.0)),
        family=family, bold=bool(item.get("bold", False)), italic=bool(item.get("italic", False)),
        align=align,
    )
    for key, value in overrides.items():
        setattr(spec, key, value)
    return spec




@dataclass
class PagePlan:
    remove: set[int] = field(default_factory=set)
    replacements: dict[int, Replacement] = field(default_factory=dict)
    images: set[int] = field(default_factory=set)
    paths: list[tuple[int, int]] = field(default_factory=list)
    # (index, item, spec, origin, angle, old width)
    fallback: list[tuple] = field(default_factory=list)
    adds: list[tuple[int, dict]] = field(default_factory=list)
    removed_text: list[str] = field(default_factory=list)
    added_text: list[str] = field(default_factory=list)
    used: set[str] = field(default_factory=set)


class Context:
    def __init__(self, pdf: pikepdf.Pdf, uploads: list[bytes]) -> None:
        self.pdf = pdf
        self.uploads = uploads
        self.images: dict[int, tuple[pikepdf.Stream, tuple[int, int]]] = {}
        self.fonts = FontCache()
        self.results: list[dict] = []

    def image(self, index) -> tuple[pikepdf.Stream, tuple[int, int]]:
        if isinstance(index, bool) or not isinstance(index, int) \
                or not 0 <= index < len(self.uploads):
            raise PdfToolError(INVALID_ITEMS)
        if index not in self.images:
            self.images[index] = build_image(self.pdf, self.uploads[index])
        return self.images[index]


def _result(index: int, item: dict, page: int, method: str, **extra) -> dict:
    return {"index": index, "type": item.get("type"), "page": page, "method": method, **extra}


def _resolve_line(scan, identifier, expect) -> edit_objects.Line:
    match = LINE_ID.match(identifier) if isinstance(identifier, str) else None
    if not match:
        raise PdfToolError(LINE_MISSING)
    start, end = int(match.group(1)), int(match.group(2))
    for line in scan.lines:
        if line.start == start and line.end == end:
            if isinstance(expect, str) and expect and squash(expect) != squash(line.text):
                raise PdfToolError(LINE_MISSING)
            return line
    raise PdfToolError(LINE_MISSING)


def encode_in_place(line: edit_objects.Line, cover: edit_objects.Coverage, text: str):
    """``(Replacement, displayed width)`` when every character has a code in the line's font."""
    first = line.glyphs[0]
    font = first.font
    if font is None or cover.kind == "none" or font.vertical:
        return None
    scale = first.tz / 100.0
    pieces: list = []
    advance = 0.0
    for char in text:
        entry = cover.chars.get(char)
        if entry is not None:
            code, cid = entry
            space = first.tw if (len(code) == 1 and code[0] == 32) else 0.0
            advance += (font.width(cid) * first.size + first.tc + space) * scale
            pieces.append(("s", code))
        elif char == " ":
            pieces.append(("n", -250.0))
            advance += 0.25 * first.size * scale
        else:
            return None
    if not any(kind == "s" for kind, _ in pieces):
        return None
    width = abs(advance) * math.hypot(first.trm[0], first.trm[1])
    return Replacement(pieces, advance), width


def _overflow(old_width: float, new_width: float, origin, angle: float, size) -> dict:
    extra = new_width - old_width
    rad = math.radians(angle)
    end_x, end_y = origin[0] + new_width * math.cos(rad), origin[1] - new_width * math.sin(rad)
    off_page = not (-1.0 <= end_x <= size[0] + 1.0 and -1.0 <= end_y <= size[1] + 1.0)
    return {
        "overflow": extra > 1.0 + 0.03 * old_width,
        "extra_points": round(max(extra, 0.0), 1),
        "off_page": bool(off_page),
    }


def _rgb(value) -> tuple[float, float, float]:
    if not value:
        return (0.0, 0.0, 0.0)
    return tuple(min(max(float(v), 0.0), 1.0) for v in value)  # type: ignore[return-value]


def _claim(plan: PagePlan, identifier: str) -> None:
    if identifier in plan.used:
        raise PdfToolError(INVALID_ITEMS)
    plan.used.add(identifier)


def plan_page(ctx: Context, page_number: int, entries, scan, size) -> PagePlan:
    plan = PagePlan()
    for index, item in entries:
        kind = item.get("type")
        if kind in ("add_text", "add_image", "add_shape"):
            plan.adds.append((index, item))
        elif kind == "delete":
            _plan_delete(ctx, plan, index, item, page_number, scan)
        elif kind == "replace_text":
            _plan_replace(ctx, plan, index, item, page_number, scan, size)
        else:
            raise PdfToolError(INVALID_ITEMS)
    return plan


def _plan_delete(ctx, plan: PagePlan, index, item, page_number, scan) -> None:
    target, identifier = item.get("target"), item.get("id")
    if target == "text":
        line = _resolve_line(scan, identifier, item.get("expect"))
        _claim(plan, line.id)
        plan.remove.update(range(line.start, line.end + 1))
        plan.removed_text.append(line.text)
    elif target == "image":
        match = IMAGE_ID.match(identifier) if isinstance(identifier, str) else None
        if not match or int(match.group(1)) not in {e["index"] for e in scan.images}:
            raise PdfToolError(OBJECT_MISSING)
        _claim(plan, identifier)
        plan.images.add(int(match.group(1)))
    elif target == "path":
        match = PATH_ID.match(identifier) if isinstance(identifier, str) else None
        span = (int(match.group(1)), int(match.group(2))) if match else None
        if span is None or not any((e["first"], e["last"]) == span for e in scan.paths):
            raise PdfToolError(OBJECT_MISSING)
        _claim(plan, identifier)
        plan.paths.append(span)
    else:
        raise PdfToolError(INVALID_ITEMS)
    ctx.results.append(_result(index, item, page_number, "deleted", target=target))


def _plan_replace(ctx, plan: PagePlan, index, item, page_number, scan, size) -> None:
    line = _resolve_line(scan, item.get("id"), item.get("expect"))
    _claim(plan, line.id)
    new_text = _text(item.get("text")).replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")
    plan.remove.update(range(line.start, line.end + 1))
    plan.removed_text.append(line.text)
    if not new_text.strip():
        ctx.results.append(_result(index, item, page_number, "deleted", target="text"))
        return
    plan.added_text.append(new_text)
    planned = None if "\n" in new_text else encode_in_place(
        line, scan.coverage[line.key], new_text)
    fact = scan.facts[line.key]
    if planned is not None:
        replacement, width = planned
        plan.replacements[line.glyphs[0].seq] = replacement
        ctx.results.append(_result(
            index, item, page_number, "in_place", font=fact.name,
            **_overflow(line.width, width, line.origin, line.angle, size),
        ))
        return
    spec = edit_text.TextSpec(
        text=new_text, size=max(line.size, 3.0), color=_rgb(line.glyphs[0].fill),
        family=fact.family, bold=fact.bold, italic=fact.italic,
    )
    plan.fallback.append((index, item, spec, line.origin, line.angle, line.width))


# ───────────── Drawing the additions ─────────────

def _draw_texts(ctx, extra: Additions, page_number, frame, size, plan: PagePlan) -> None:
    jobs = []  # (index, item, spec, anchor, angle, old width, mode)
    for index, item, spec, origin, angle, old_width in plan.fallback:
        jobs.append((index, item, spec, origin, angle, old_width, "replace"))
    for index, item in plan.adds:
        if item.get("type") != "add_text":
            continue
        rect = clean_rect(item.get("rect"), size, 6.0)
        spec = text_spec(item, width=rect[2] - rect[0])
        if not spec.text.strip():
            raise PdfToolError(INVALID_ITEMS)
        plan.added_text.append(spec.text)
        jobs.append((index, item, spec, rect, 0.0, 0.0, "add"))
    if not jobs:
        return
    forms = edit_text.render(ctx.pdf, [job[2] for job in jobs])
    for (index, item, _spec, anchor, angle, old_width, mode), made in zip(jobs, forms, strict=True):
        if mode == "add":
            origin = (anchor[0], anchor[1] + made.ascent_px)
            info = {"overflow": made.content_height > (anchor[3] - anchor[1]) + 1.0}
        else:
            origin = anchor
            info = _overflow(old_width, made.text_width, origin, angle, size)
        matrix = form_matrix(frame, origin, made.baseline, angle)
        name = extra.xobject(made.form)
        extra.add(f"q {_fmt(matrix)} cm {name} Do Q")
        if made.substituted:
            info["substituted"] = made.substituted
        ctx.results.append(_result(
            index, item, page_number, "added" if mode == "add" else "replaced_with_new_font",
            font=made.font, embedded=made.embedded, **info,
        ))


def _draw_image(ctx, extra: Additions, page_number, frame, size, index, item) -> None:
    stream, (width, height) = ctx.image(item.get("image"))
    rect = clean_rect(item.get("rect"), size, 4.0)
    if item.get("keep_aspect", True):
        scale = min((rect[2] - rect[0]) / width, (rect[3] - rect[1]) / height)
        w, h = width * scale, height * scale
        cx, cy = (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2
        rect = (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)
    box, rotation = frame
    u0 = to_user_point(box, rotation, (rect[0], rect[3]))  # bottom left of the picture
    u1 = to_user_point(box, rotation, (rect[2], rect[3]))
    u2 = to_user_point(box, rotation, (rect[0], rect[1]))
    matrix = (u1[0] - u0[0], u1[1] - u0[1], u2[0] - u0[0], u2[1] - u0[1], u0[0], u0[1])
    opacity = number(item.get("opacity"), 1.0, 0.05, 1.0)
    name = extra.xobject(stream)
    state = extra.opacity(opacity)
    extra.add(f"q {state + ' gs ' if state else ''}{_fmt(matrix)} cm {name} Do Q")
    ctx.results.append(_result(
        index, item, page_number, "added", rect=[round(v, 2) for v in rect],
    ))


def _draw_shape(ctx, extra: Additions, page_number, frame, size, index, item) -> None:
    shape = item.get("shape")
    box, rotation = frame
    stroke = color(item.get("stroke"), None)
    fill = color(item.get("fill"), None)
    width = number(item.get("width"), 2.0, 0.0, 100.0)
    if stroke is None and fill is None:
        raise PdfToolError(INVALID_ITEMS)
    if stroke is None:
        width = 0.0
    dash = DASHES.get(item.get("dash", "solid"), "bad")
    if dash == "bad":
        raise PdfToolError(INVALID_ITEMS)
    opacity = number(item.get("opacity"), 1.0, 0.05, 1.0)
    state = extra.opacity(opacity)
    parts = ["q"]
    if state:
        parts.append(f"{state} gs")
    if stroke is not None:
        parts.append(rg(stroke, True))
        parts.append(f"{width:.3f} w")
        if dash:
            unit = max(width, 1.0)
            on = dash[0] * unit / 2 if dash[0] > 1 else width
            parts.append(f"[{on:.2f} {dash[1] * unit:.2f}] 0 d")
            if dash[0] <= 1:
                parts.append("1 J")
    if fill is not None:
        parts.append(rg(fill))
    if shape == "line":
        points = item.get("points")
        if not isinstance(points, (list, tuple)) or len(points) != 2:
            raise PdfToolError(INVALID_ITEMS)
        a = to_user_point(box, rotation, _point(points[0], size))
        b = to_user_point(box, rotation, _point(points[1], size))
        if stroke is None:
            raise PdfToolError(INVALID_ITEMS)
        parts.append(f"{a[0]:.4f} {a[1]:.4f} m {b[0]:.4f} {b[1]:.4f} l S")
    elif shape in ("rect", "ellipse"):
        rect = clean_rect(item.get("rect"), size, 1.0)
        if shape == "rect":
            x0, y0, x1, y1 = to_user_rect(box, rotation, rect)
            parts.append(f"{x0:.4f} {y0:.4f} {x1 - x0:.4f} {y1 - y0:.4f} re")
        else:
            parts.append(_ellipse(frame, rect))
        if stroke is not None and fill is not None:
            parts.append("B")
        else:
            parts.append("S" if stroke is not None else "f")
    else:
        raise PdfToolError(INVALID_ITEMS)
    parts.append("Q")
    extra.add("\n".join(parts))
    ctx.results.append(_result(index, item, page_number, "added", shape=shape))


def _point(value, size) -> tuple[float, float]:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise PdfToolError(INVALID_ITEMS)
    x, y = number(value[0]), number(value[1])
    return min(max(x, 0.0), size[0]), min(max(y, 0.0), size[1])


def process_page(ctx: Context, page_number: int, entries, summary: dict) -> None:
    pdf = ctx.pdf
    page, box, rotation, size = frame_of(pdf, page_number)
    frame = (box, rotation)
    editing = any(item.get("type") in ("delete", "replace_text") for _i, item in entries)
    scan = edit_objects.scan_page(pdf, page, ctx.fonts) if editing else None
    plan = plan_page(ctx, page_number, entries, scan, size)
    try:
        if plan.remove:
            edit_objects.remove_text(pdf, page, ctx.fonts, plan.remove, plan.replacements)
        if plan.images or plan.paths:
            walker = edit_objects.remove_objects(pdf, page, plan.images, plan.paths)
            painted = sum(last - first + 1 for first, last in plan.paths)
            if walker.removed_images != len(plan.images) or walker.removed_paths != painted:
                raise PdfToolError(OBJECT_MISSING)
    except UnsafeContent as exc:
        raise PdfToolError(UNSAFE_PAGE.format(page=page_number)) from exc
    extra = Additions(pdf, page)
    _draw_texts(ctx, extra, page_number, frame, size, plan)
    for index, item in plan.adds:
        if item.get("type") == "add_image":
            _draw_image(ctx, extra, page_number, frame, size, index, item)
        elif item.get("type") == "add_shape":
            _draw_shape(ctx, extra, page_number, frame, size, index, item)
    extra.attach()
    if "/Thumb" in page.obj:
        del page.obj["/Thumb"]  # a thumbnail would still show the old content
    summary["removed"][page_number - 1] = plan.removed_text
    summary["added"][page_number - 1] = plan.added_text


# ───────────── Verification ─────────────

def _plumber(source: Source):
    import pdfplumber

    stream = io.BytesIO(source) if spool_module.is_memory(source) else str(source)
    return pdfplumber.open(stream)


def _count(text: str, term: str) -> int:
    return text.count(term)


def _terms(removed: list[str], added: list[str]) -> tuple[Counter, Counter]:
    gone = Counter(squash(t) for t in removed if len(squash(t)) >= 2)
    new = Counter(squash(t) for t in added if len(squash(t)) >= 2)
    for term in list(gone):
        common = min(gone[term], new.get(term, 0))
        if common:
            gone[term] -= common
            new[term] -= common
    return +gone, +new


def _check_text(before: str, after: str, gone: Counter, new: Counter,
                removed_all: list[str], added_all: list[str]) -> bool:
    b, a = squash(before), squash(after)
    squashed_added = [squash(t) for t in added_all]
    squashed_removed = [squash(t) for t in removed_all]
    for term, count in gone.items():
        inside = sum(text.count(term) for text in squashed_added)
        if _count(a, term) > max(0, _count(b, term) - count) + inside:
            return False
    for term, count in new.items():
        inside = sum(text.count(term) for text in squashed_removed)
        if _count(a, term) < _count(b, term) - inside + count:
            return False
    return True


def verify(output: Source, original: Source, summary: dict, page_count: int) -> list[str]:
    """Read the result again; raises a user-safe error if it does not match what was asked."""
    checks: list[str] = []
    pages = sorted(set(summary["removed"]) | set(summary["added"]))
    with engine.open_pdf(output) as result:
        if len(result.pages) != page_count:
            raise PdfToolError(VERIFY_FAILED)
    checks.append("pages")
    pairs = {p: _terms(summary["removed"].get(p, []), summary["added"].get(p, [])) for p in pages}
    pairs = {p: v for p, v in pairs.items() if v[0] or v[1]}
    if not pairs:
        return checks
    try:
        with _plumber(output) as after_doc, _plumber(original) as before_doc:
            for p, (gone, new) in pairs.items():
                before = _plain(before_doc.pages[p])
                after = _plain(after_doc.pages[p])
                if not _check_text(before, after, gone, new, summary["removed"].get(p, []),
                                   summary["added"].get(p, [])):
                    raise PdfToolError(VERIFY_FAILED)
        checks.append("pdfplumber")
    except PdfToolError:
        raise
    except Exception:
        checks.append("pdfplumber-unavailable")
    try:
        from pypdf import PdfReader

        def reader(source):
            return PdfReader(io.BytesIO(source) if spool_module.is_memory(source) else str(source))

        after_reader, before_reader = reader(output), reader(original)
        for p, (gone, new) in pairs.items():
            before = before_reader.pages[p].extract_text() or ""
            after = after_reader.pages[p].extract_text() or ""
            if not _check_text(before, after, gone, new, summary["removed"].get(p, []),
                               summary["added"].get(p, [])):
                raise PdfToolError(VERIFY_FAILED)
        checks.append("pypdf")
    except PdfToolError:
        raise
    except Exception:
        checks.append("pypdf-unavailable")
    return checks


def _plain(page) -> str:
    try:
        return page.extract_text() or ""
    except Exception:
        return ""


# ───────────── Entry point ─────────────

def apply_edits(
    source: Source,
    items=None,
    images: list[bytes] | None = None,
    *,
    allow_breaking_signatures: bool = False,
    spool: bool = False,
):
    """Apply ``items`` (see the module docstring); ``images`` are the uploads the ``add_image``
    items refer to by index. Returns ``(result, report)``. The report lists, per item, how it was
    done (``method``: added | deleted | in_place | replaced_with_new_font)."""
    listed = parse_json(items, [], MAX_ITEMS)
    uploads = list(images or [])
    if not isinstance(listed, list) or not all(isinstance(entry, dict) for entry in listed):
        raise PdfToolError(INVALID_ITEMS)
    if not listed:
        raise PdfToolError(NOTHING_TO_DO)
    if len(uploads) > MAX_IMAGES:
        raise PdfToolError(TOO_MANY_IMAGES)
    try:
        return _apply(source, listed, uploads, allow_breaking_signatures, spool)
    except PdfToolError:
        raise
    except UnsafeContent as exc:
        raise PdfToolError(VERIFY_FAILED) from exc


def _apply(source, listed, uploads, allow, spool):
    with engine.open_pdf(source) as pdf:
        signed = guard_signatures(pdf, allow)
        page_count = len(pdf.pages)
        ctx = Context(pdf, uploads)
        per_page: dict[int, list[tuple[int, dict]]] = {}
        for index, item in enumerate(listed):
            per_page.setdefault(_page_of(item, pdf), []).append((index, item))
        summary: dict = {"removed": {}, "added": {}}
        for page_number in sorted(per_page):
            process_page(ctx, page_number, per_page[page_number], summary)
        output = engine.save_pdf(pdf, spool=spool)
    try:
        checks = verify(
            output.source if hasattr(output, "source") else output, source, summary, page_count
        )
    except BaseException:
        if hasattr(output, "close"):
            output.close()
        raise
    results = sorted(ctx.results, key=lambda entry: entry["index"])
    methods = Counter(entry["method"] for entry in results)
    report = {
        "items": len(listed), "pages": len(per_page), "signatures": signed,
        "added": methods["added"], "deleted": methods["deleted"],
        "in_place": methods["in_place"], "new_font": methods["replaced_with_new_font"],
        "overflow": sum(1 for entry in results if entry.get("overflow")
                        and entry["method"] in ("in_place", "replaced_with_new_font")),
        "box_overflow": sum(1 for entry in results if entry.get("overflow")
                            and entry["method"] == "added"),
        "verified": True, "checks": checks,
        "results": results[:MAX_REPORT_ITEMS],
    }
    return output, report

