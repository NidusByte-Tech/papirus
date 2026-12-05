"""Reading AcroForm fields: the field tree, inherited attributes, types, widgets and where each
widget sits on its page.

Field types reported to the UI: ``text``, ``multiline``, ``checkbox``, ``radio`` (a group),
``combo``, ``list``, ``signature``; push buttons are ignored. Rectangles are in *displayed*
points (origin top left of the visible page after /Rotate, CropBox honoured), the system of
Crop, Redact and Sign.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import pikepdf

from .crop_service import page_rotation, visible_box
from .redact_engine import user_rect_to_display

FF_READONLY = 1 << 0
FF_REQUIRED = 1 << 1
FF_MULTILINE = 1 << 12
FF_PASSWORD = 1 << 13
FF_RADIO = 1 << 15
FF_PUSHBUTTON = 1 << 16
FF_COMBO = 1 << 17
FF_EDIT = 1 << 18
FF_MULTISELECT = 1 << 21
FF_COMB = 1 << 24

MAX_FIELDS = 20_000
MAX_DEPTH = 40


@dataclass
class FormField:
    name: str
    node: pikepdf.Dictionary  # the terminal field dictionary
    ft: str  # /Tx /Btn /Ch /Sig
    flags: int
    widgets: list[pikepdf.Dictionary] = field(default_factory=list)

    @property
    def kind(self) -> str:
        if self.ft == "/Tx":
            return "multiline" if self.flags & FF_MULTILINE else "text"
        if self.ft == "/Btn":
            if self.flags & FF_PUSHBUTTON:
                return "button"
            return "radio" if self.flags & FF_RADIO else "checkbox"
        if self.ft == "/Ch":
            return "combo" if self.flags & FF_COMBO else "list"
        if self.ft == "/Sig":
            return "signature"
        return "unknown"

    @property
    def readonly(self) -> bool:
        return bool(self.flags & FF_READONLY)

    @property
    def required(self) -> bool:
        return bool(self.flags & FF_REQUIRED)


def inherited(node: pikepdf.Dictionary, key: str):
    """A field attribute, looked up through the /Parent chain."""
    for _ in range(MAX_DEPTH):
        if key in node:
            return node[key]
        parent = node.get("/Parent")
        if parent is None:
            return None
        node = parent
    return None


def acroform(pdf: pikepdf.Pdf) -> pikepdf.Dictionary | None:
    try:
        form = pdf.Root.get("/AcroForm")
    except (pikepdf.PdfError, AttributeError):
        return None
    return form if isinstance(form, pikepdf.Dictionary) else None


def xfa_state(pdf: pikepdf.Pdf, fields: list[FormField] | None = None) -> str:
    """``none``, ``hybrid`` (XFA next to AcroForm fields) or ``only`` (XFA without fields)."""
    form = acroform(pdf)
    if form is None or "/XFA" not in form:
        return "none"
    fields = collect_fields(pdf) if fields is None else fields
    return "hybrid" if any(item.kind != "button" for item in fields) else "only"


def text_of(value) -> str:
    try:
        return str(value)
    except (pikepdf.PdfError, ValueError, UnicodeError):
        return ""


def collect_fields(pdf: pikepdf.Pdf) -> list[FormField]:
    form = acroform(pdf)
    if form is None:
        return []
    out: list[FormField] = []
    seen: set[tuple[int, int]] = set()
    names: set[str] = set()

    def visit(node, prefix: str, depth: int) -> None:
        if depth > MAX_DEPTH or len(out) >= MAX_FIELDS or not isinstance(node, pikepdf.Dictionary):
            return
        marker = node.objgen
        if marker != (0, 0):
            if marker in seen:
                return
            seen.add(marker)
        partial = node.get("/T")
        name = prefix
        if partial is not None:
            name = f"{prefix}.{text_of(partial)}" if prefix else text_of(partial)
        kids = node.get("/Kids")
        kid_list = [kid for kid in kids if isinstance(kid, pikepdf.Dictionary)] if kids else []
        field_kids = [kid for kid in kid_list if "/T" in kid]
        if field_kids:
            for kid in field_kids:
                visit(kid, name, depth + 1)
            return
        ft = inherited(node, "/FT")
        if ft is None or not name or name in names:
            return
        try:
            flags = int(inherited(node, "/Ff") or 0)
        except (TypeError, ValueError, pikepdf.PdfError):
            flags = 0
        widgets = kid_list if kid_list else [node]
        names.add(name)
        out.append(FormField(name, node, str(ft), flags, widgets))

    try:
        for node in form.get("/Fields", []):
            visit(node, "", 0)
    except (pikepdf.PdfError, TypeError):
        pass
    return out


def widget_pages(pdf: pikepdf.Pdf) -> dict[tuple[int, int], int]:
    """Widget (annotation) object id -> 0-based page index."""
    found: dict[tuple[int, int], int] = {}
    for index, page in enumerate(pdf.pages):
        try:
            annots = page.obj.get("/Annots", [])
            for annot in annots:
                if isinstance(annot, pikepdf.Dictionary) and annot.objgen != (0, 0):
                    found.setdefault(annot.objgen, index)
        except (pikepdf.PdfError, TypeError):
            continue
    return found


def rect_of(widget: pikepdf.Dictionary) -> tuple[float, float, float, float] | None:
    try:
        x0, y0, x1, y1 = (float(item) for item in widget["/Rect"])
    except (KeyError, TypeError, ValueError, pikepdf.PdfError):
        return None
    return min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)


def on_state(widget: pikepdf.Dictionary) -> str | None:
    """Export value of a checkbox/radio widget: the /N appearance key other than /Off."""
    try:
        normal = widget.get("/AP", {}).get("/N")
        if isinstance(normal, pikepdf.Dictionary) and not isinstance(normal, pikepdf.Stream):
            for key in normal:
                if key != "/Off":
                    return str(key)[1:]
    except (pikepdf.PdfError, AttributeError, TypeError):
        pass
    return None


def widget_exports(item: FormField) -> list[str]:
    """Export value per widget of a checkbox / radio group."""
    options = item.node.get("/Opt")
    labels = []
    if isinstance(options, pikepdf.Array):
        labels = [text_of(entry) for entry in options]
    exports = []
    for number, widget in enumerate(item.widgets):
        name = on_state(widget)
        if name is None:
            name = (
                labels[number] if number < len(labels) and item.kind == "radio"
                else (f"Choice{number + 1}" if item.kind == "radio" else "Yes")
            )
        exports.append(name)
    return exports


def choice_options(item: FormField) -> list[dict[str, str]]:
    raw = inherited(item.node, "/Opt")
    result: list[dict[str, str]] = []
    if not isinstance(raw, pikepdf.Array):
        return result
    for entry in raw:
        if isinstance(entry, pikepdf.Array) and len(entry) >= 2:
            result.append({"value": text_of(entry[0]), "label": text_of(entry[1])})
        else:
            text = text_of(entry)
            result.append({"value": text, "label": text})
    return result


def current_value(item: FormField):
    value = inherited(item.node, "/V")
    kind = item.kind
    if kind in ("checkbox", "radio"):
        if value is None or str(value) == "/Off":
            return "" if kind == "radio" else False
        return str(value)[1:] if kind == "radio" else True
    if kind == "list" and isinstance(value, pikepdf.Array):
        return [text_of(entry) for entry in value]
    if kind in ("list",) and value is not None:
        return [text_of(value)]
    if value is None:
        return ""
    if isinstance(value, pikepdf.Stream):
        try:
            return value.read_bytes().decode("utf-8", "replace")
        except (pikepdf.PdfError, ValueError):
            return ""
    return text_of(value)


_DA_FONT = re.compile(r"/(\S+)\s+([\d.]+)\s+Tf")
_DA_GRAY = re.compile(r"([\d.]+)\s+g\b")
_DA_RGB = re.compile(r"([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+rg\b")
_DA_CMYK = re.compile(r"([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+k\b")


def default_appearance(pdf: pikepdf.Pdf, item: FormField) -> dict:
    """Font name, size and colour of the field's /DA, plus the base font behind that name."""
    form = acroform(pdf)
    raw = inherited(item.node, "/DA")
    if raw is None and form is not None:
        raw = form.get("/DA")
    text = text_of(raw) if raw is not None else ""
    info = {"font": "Helv", "size": 0.0, "color": (0.0, 0.0, 0.0), "base": "Helvetica"}
    match = _DA_FONT.search(text)
    if match:
        info["font"], info["size"] = match.group(1), float(match.group(2))
    if m := _DA_CMYK.search(text):
        c, mm, y, k = (float(v) for v in m.groups())
        info["color"] = ((1 - c) * (1 - k), (1 - mm) * (1 - k), (1 - y) * (1 - k))
    elif m := _DA_RGB.search(text):
        info["color"] = tuple(float(v) for v in m.groups())
    elif m := _DA_GRAY.search(text):
        gray = float(m.group(1))
        info["color"] = (gray, gray, gray)
    try:
        resources = inherited(item.node, "/DR") or (form.get("/DR") if form is not None else None)
        base = resources["/Font"][f"/{info['font']}"]["/BaseFont"]
        info["base"] = str(base)[1:]
    except (KeyError, TypeError, AttributeError, pikepdf.PdfError):
        info["base"] = info["font"]
    return info


def displayed_rect(pdf: pikepdf.Pdf, page_index: int, rect) -> list[float]:
    page = pdf.pages[page_index]
    box, rotation = visible_box(page), page_rotation(page)
    x0, y0, x1, y1 = user_rect_to_display(box, rotation, rect)
    return [round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)]


def signature_signed(item: FormField) -> bool:
    return inherited(item.node, "/V") is not None
