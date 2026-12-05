"""Fill and flatten AcroForms (roadmap #24 and #25).

* ``list_fields`` describes every field for the UI (type, value, options, flags, widgets with page
  and displayed-point rectangles).
* ``fill_form`` sets values, writes real appearance streams (``forms_appearance``; a Unicode font
  is embedded when the text needs one), fixes checkbox / radio export values and optionally
  flattens. Files with digital signatures are refused unless ``allow_breaking_signatures``.
* ``flatten_pdf`` merges widget appearances into the page content (QPDF's flattener: honours
  /Rotate and each appearance's /Matrix and /BBox), then removes widgets and the AcroForm.
  Other annotations are kept unless ``flatten_all``.

XFA: a form that only has XFA data (no AcroForm fields) is detected and refused; in a hybrid form
the AcroForm part is used and the /XFA entry is removed (its data would be stale).
"""

from __future__ import annotations

import io
import json

import pikepdf

from . import engine
from .errors import PdfToolError
from .forms_appearance import WidgetLook, render
from .forms_core import (
    FF_COMB,
    FF_EDIT,
    FF_MULTISELECT,
    FF_PASSWORD,
    FormField,
    acroform,
    choice_options,
    collect_fields,
    current_value,
    default_appearance,
    displayed_rect,
    inherited,
    rect_of,
    signature_signed,
    widget_exports,
    widget_pages,
    xfa_state,
)
from .sign_visual import count_signatures
from .spool import Source

XFA_ONLY = "Bu PDF yalnızca XFA (dinamik) form içeriyor; bu biçim desteklenmiyor."
NO_FORM = "Bu PDF'te doldurulacak form alanı yok."
NO_FLATTEN = "Bu PDF'te düzleştirilecek form alanı veya ek açıklama yok."
SIGNED = (
    "Bu PDF dijital imza içeriyor; değiştirmek imzaları geçersiz kılar. "
    "Devam etmek için onay verin."
)
INVALID_VALUES = "Geçersiz form değerleri."
MAX_VALUES = 20_000
MAX_TEXT = 100_000


# ───────────── Listing ─────────────

def list_fields(source: Source) -> dict:
    with engine.open_pdf(source) as pdf:
        fields = collect_fields(pdf)
        xfa = xfa_state(pdf, fields)
        pages = widget_pages(pdf)
        result = []
        for item in fields:
            kind = item.kind
            if kind in ("button", "unknown"):
                continue
            exports = widget_exports(item) if kind in ("checkbox", "radio") else []
            widgets = []
            for number, widget in enumerate(item.widgets):
                rect = rect_of(widget)
                index = pages.get(widget.objgen) if widget.objgen != (0, 0) else None
                if rect is None or index is None:
                    continue
                entry = {"page": index + 1, "rect": displayed_rect(pdf, index, rect)}
                if exports:
                    entry["export"] = exports[number]
                widgets.append(entry)
            if not widgets:
                continue
            record = {
                "name": item.name,
                "type": kind,
                "value": current_value(item),
                "required": item.required,
                "readonly": item.readonly or kind == "signature",
                "max_length": 0,
                "password": False,
                "widgets": widgets,
            }
            if kind in ("text", "multiline"):
                record["max_length"] = int(inherited(item.node, "/MaxLen") or 0)
                record["password"] = bool(item.flags & FF_PASSWORD)
            if kind == "radio":
                record["options"] = [
                    {"value": value, "label": value} for value in dict.fromkeys(exports)
                ]
            elif kind in ("combo", "list"):
                record["options"] = choice_options(item)
                record["multiple"] = bool(item.flags & FF_MULTISELECT)
                record["editable"] = bool(item.flags & FF_EDIT)
            elif kind == "checkbox":
                record["on_value"] = exports[0] if exports else "Yes"
            elif kind == "signature":
                record["signed"] = signature_signed(item)
            result.append(record)
        return {
            "pages": len(pdf.pages),
            "xfa": xfa,
            "signatures": count_signatures(pdf),
            "fields": result,
        }


# ───────────── Values ─────────────

def parse_values(raw: str | dict | None) -> dict:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw or "{}")
        except ValueError as exc:
            raise PdfToolError(INVALID_VALUES) from exc
    if raw is None:
        raw = {}
    if not isinstance(raw, dict) or len(raw) > MAX_VALUES:
        raise PdfToolError(INVALID_VALUES)
    for name, value in raw.items():
        if not isinstance(name, str):
            raise PdfToolError(INVALID_VALUES)
        if isinstance(value, list):
            if not all(isinstance(entry, str) for entry in value):
                raise PdfToolError(INVALID_VALUES)
        elif value is not None and not isinstance(value, (str, bool, int, float)):
            raise PdfToolError(INVALID_VALUES)
        if isinstance(value, str) and len(value) > MAX_TEXT:
            raise PdfToolError(INVALID_VALUES)
    return raw


def _truthy(value) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on", "evet", "x"}
    return bool(value)


def _is_empty(item: FormField, value) -> bool:
    kind = item.kind
    if kind == "checkbox":
        return not value
    if isinstance(value, list):
        return not any(str(entry).strip() for entry in value)
    return not str(value).strip() if kind != "radio" else not value


# ───────────── Button appearances (only when the file has none) ─────────────

def _form_stream(pdf: pikepdf.Pdf, data: str, width: float, height: float) -> pikepdf.Stream:
    stream = pikepdf.Stream(pdf, data.encode("latin-1"))
    stream["/Type"] = pikepdf.Name.XObject
    stream["/Subtype"] = pikepdf.Name.Form
    stream["/BBox"] = pikepdf.Array([0, 0, width, height])
    return stream


def _button_streams(pdf: pikepdf.Pdf, width: float, height: float, radio: bool):
    frame = f"0.6 G 1 w {0.5:g} {0.5:g} {width - 1:g} {height - 1:g} re S " if not radio else ""
    if radio:
        radius = min(width, height) / 2
        centre_x, centre_y, dot = width / 2, height / 2, radius * 0.45
        k = 0.5523
        on = (
            f"q 0 g {centre_x + dot:g} {centre_y:g} m "
            f"{centre_x + dot:g} {centre_y + dot * k:g} {centre_x + dot * k:g} {centre_y + dot:g} "
            f"{centre_x:g} {centre_y + dot:g} c "
            f"{centre_x - dot * k:g} {centre_y + dot:g} {centre_x - dot:g} {centre_y + dot * k:g} "
            f"{centre_x - dot:g} {centre_y:g} c "
            f"{centre_x - dot:g} {centre_y - dot * k:g} {centre_x - dot * k:g} {centre_y - dot:g} "
            f"{centre_x:g} {centre_y - dot:g} c "
            f"{centre_x + dot * k:g} {centre_y - dot:g} {centre_x + dot:g} {centre_y - dot * k:g} "
            f"{centre_x + dot:g} {centre_y:g} c f Q"
        )
    else:
        stroke = max(1.0, min(width, height) * 0.12)
        on = (
            f"q {frame}0 G {stroke:g} w 1 J 1 j {width * 0.2:g} {height * 0.5:g} m "
            f"{width * 0.42:g} {height * 0.22:g} l {width * 0.8:g} {height * 0.78:g} l S Q"
        )
    off = f"q {frame}Q" if frame else ""
    return _form_stream(pdf, on, width, height), _form_stream(pdf, off, width, height)


def _ensure_button_appearance(pdf: pikepdf.Pdf, item: FormField, exports: list[str]) -> None:
    for number, widget in enumerate(item.widgets):
        rect = rect_of(widget)
        if rect is None:
            continue
        name = exports[number]
        normal = widget.get("/AP", {}).get("/N") if "/AP" in widget else None
        if isinstance(normal, pikepdf.Dictionary) and not isinstance(normal, pikepdf.Stream) \
                and f"/{name}" in normal and "/Off" in normal:
            continue
        width, height = rect[2] - rect[0], rect[3] - rect[1]
        on, off = _button_streams(pdf, width, height, item.kind == "radio")
        widget["/AP"] = pikepdf.Dictionary(
            N=pikepdf.Dictionary({f"/{name}": on, "/Off": off})
        )


def _set_button(pdf: pikepdf.Pdf, item: FormField, value) -> None:
    exports = widget_exports(item)
    _ensure_button_appearance(pdf, item, exports)
    if item.kind == "checkbox":
        checked = _truthy(value)
        on = exports[0]
        item.node["/V"] = pikepdf.Name(f"/{on}" if checked else "/Off")
        for widget in item.widgets:
            widget["/AS"] = pikepdf.Name(f"/{on}" if checked else "/Off")
        return
    chosen = str(value) if value not in (None, False) else ""
    if chosen and chosen not in exports:
        raise PdfToolError(f"{item.name} alanı için geçersiz seçenek.")
    item.node["/V"] = pikepdf.Name(f"/{chosen}" if chosen else "/Off")
    for widget, export in zip(item.widgets, exports, strict=False):
        widget["/AS"] = pikepdf.Name(f"/{export}" if chosen and export == chosen else "/Off")


# ───────────── Text and choice fields ─────────────

def _set_text(item: FormField, value) -> None:
    text = "" if value is None else str(value)
    limit = int(inherited(item.node, "/MaxLen") or 0)
    if limit and len(text) > limit:
        raise PdfToolError(f"{item.name} alanı en fazla {limit} karakter olabilir.")
    if item.kind == "text":
        text = text.replace("\r", " ").replace("\n", " ")
    item.node["/V"] = pikepdf.String(text)
    if "/RV" in item.node:
        del item.node["/RV"]


def _set_choice(item: FormField, value) -> None:
    options = choice_options(item)
    known = {option["value"] for option in options}
    values = [str(entry) for entry in value] if isinstance(value, list) else (
        [] if value in (None, "") else [str(value)]
    )
    if not item.flags & FF_EDIT or item.kind == "list":
        for entry in values:
            if entry not in known:
                raise PdfToolError(f"{item.name} alanı için geçersiz seçenek.")
    if item.kind == "list" and item.flags & FF_MULTISELECT:
        item.node["/V"] = pikepdf.Array([pikepdf.String(entry) for entry in values])
    elif values:
        item.node["/V"] = pikepdf.String(values[0])
    else:
        item.node["/V"] = pikepdf.String("")
    if item.kind == "list":
        order = [option["value"] for option in options]
        indexes = sorted(order.index(entry) for entry in values if entry in order)
        if indexes:
            item.node["/I"] = pikepdf.Array(indexes)
        elif "/I" in item.node:
            del item.node["/I"]


def _color(value) -> tuple[float, float, float] | None:
    try:
        numbers = [float(entry) for entry in value]
    except (TypeError, ValueError, pikepdf.PdfError):
        return None
    if len(numbers) == 1:
        return numbers[0], numbers[0], numbers[0]
    if len(numbers) == 3:
        return numbers[0], numbers[1], numbers[2]
    if len(numbers) == 4:
        c, m, y, k = numbers
        return (1 - c) * (1 - k), (1 - m) * (1 - k), (1 - y) * (1 - k)
    return None


def _look(pdf: pikepdf.Pdf, item: FormField, widget: pikepdf.Dictionary) -> WidgetLook | None:
    rect = rect_of(widget)
    if rect is None:
        return None
    width, height = rect[2] - rect[0], rect[3] - rect[1]
    if width < 1 or height < 1:
        return None
    da = default_appearance(pdf, item)
    mk = widget.get("/MK", {}) if "/MK" in widget else {}
    try:
        rotation = int(mk.get("/R", 0) or 0) % 360
    except (TypeError, ValueError, pikepdf.PdfError):
        rotation = 0
    if rotation not in (0, 90, 180, 270):
        rotation = 0
    border_width = 1.0
    try:
        if "/BS" in widget and "/W" in widget["/BS"]:
            border_width = float(widget["/BS"]["/W"])
        elif "/Border" in widget:
            border_width = float(widget["/Border"][2])
    except (TypeError, ValueError, IndexError, pikepdf.PdfError):
        pass
    kind = item.kind
    value = current_value(item)
    flags = item.flags
    options = choice_options(item) if kind in ("combo", "list") else []
    text = ""
    selected: set[int] = set()
    if kind in ("text", "multiline"):
        text = str(value)
    elif kind == "combo":
        text = next((o["label"] for o in options if o["value"] == value), str(value))
    elif kind == "list":
        chosen = set(value) if isinstance(value, list) else set()
        selected = {number for number, o in enumerate(options) if o["value"] in chosen}
    try:
        align = int(inherited(item.node, "/Q") or 0)
    except (TypeError, ValueError, pikepdf.PdfError):
        align = 0
    max_length = int(inherited(item.node, "/MaxLen") or 0)
    return WidgetLook(
        kind=kind, width=width, height=height, text=text,
        options=[o["label"] for o in options] if kind == "list" else [], selected=selected,
        align=align if align in (0, 1, 2) else 0, size=float(da["size"]), base=da["base"],
        color=da["color"], background=_color(mk.get("/BG", [])) if "/BG" in mk else None,
        border=_color(mk.get("/BC", [])) if "/BC" in mk else None,
        border_width=border_width, max_length=max_length,
        comb=bool(flags & FF_COMB) and max_length > 0 and kind == "text",
        password=bool(flags & FF_PASSWORD), rotation=rotation,
    )


def _widget_matrix(rotation: int, width: float, height: float):
    if rotation == 90:
        return [0, 1, -1, 0, width, 0]
    if rotation == 180:
        return [-1, 0, 0, -1, width, height]
    if rotation == 270:
        return [0, -1, 1, 0, 0, height]
    return None


def _needs_appearance(item: FormField) -> bool:
    for widget in item.widgets:
        normal = widget.get("/AP", {}).get("/N") if "/AP" in widget else None
        if not isinstance(normal, pikepdf.Stream):
            return True
    return False


def write_appearances(pdf: pikepdf.Pdf, items: list[FormField]) -> int:
    """Draw and attach /AP /N for every widget of the given text / choice fields."""
    jobs: list[tuple[pikepdf.Dictionary, WidgetLook]] = []
    for item in items:
        for widget in item.widgets:
            look = _look(pdf, item, widget)
            if look is not None:
                jobs.append((widget, look))
    if not jobs:
        return 0
    data = render([look for _widget, look in jobs])
    with pikepdf.open(io.BytesIO(data)) as source:
        for number, (widget, look) in enumerate(jobs):
            form = pdf.copy_foreign(pikepdf.Page(source.pages[number]).as_form_xobject())
            rect = rect_of(widget)
            matrix = _widget_matrix(look.rotation, rect[2] - rect[0], rect[3] - rect[1])
            if matrix is not None:
                form["/Matrix"] = pikepdf.Array(matrix)
            widget["/AP"] = pikepdf.Dictionary(N=form)
    return len(jobs)


# ───────────── Flatten ─────────────

def _is_widget(annot) -> bool:
    try:
        return str(annot.get("/Subtype")) == "/Widget"
    except (pikepdf.PdfError, AttributeError):
        return False


def _flatten_document(pdf: pikepdf.Pdf, flatten_all: bool) -> None:
    """Merge appearances into the pages, then drop widgets and the AcroForm."""
    stashed: list[tuple[pikepdf.Page, list]] = []
    if not flatten_all:  # keep the other annotations out of QPDF's way
        for page in pdf.pages:
            annots = page.obj.get("/Annots")
            if annots is None:
                continue
            others = [annot for annot in annots if not _is_widget(annot)]
            if others:
                stashed.append((page, others))
                page.obj["/Annots"] = pikepdf.Array(
                    [annot for annot in annots if _is_widget(annot)]
                )
    try:
        pdf.flatten_annotations("screen")
    except (pikepdf.PdfError, RuntimeError, ValueError) as exc:
        raise PdfToolError(engine.INVALID_MESSAGE) from exc
    for page in pdf.pages:  # whatever could not be drawn (no appearance): remove anyway
        annots = page.obj.get("/Annots")
        if annots is None:
            continue
        page.obj["/Annots"] = pikepdf.Array([a for a in annots if not _is_widget(a)])
    for page, others in stashed:
        current = list(page.obj.get("/Annots", []))
        page.obj["/Annots"] = pikepdf.Array(current + others)
    for page in pdf.pages:
        annots = page.obj.get("/Annots")
        if annots is not None and len(annots) == 0:
            del page.obj["/Annots"]
    if "/AcroForm" in pdf.Root:
        del pdf.Root["/AcroForm"]
    if "/NeedsRendering" in pdf.Root:
        del pdf.Root["/NeedsRendering"]


def _prepare(pdf: pikepdf.Pdf, fields: list[FormField], touched: set[int] | None = None) -> bool:
    """XFA handling and missing appearances; returns whether /XFA was removed."""
    form = acroform(pdf)
    removed = False
    if form is not None and "/XFA" in form:
        del form["/XFA"]
        if "/NeedsRendering" in pdf.Root:
            del pdf.Root["/NeedsRendering"]
        removed = True
    need = bool(form is not None and form.get("/NeedAppearances"))
    touched = touched or set()
    stale = [
        item for item in fields
        if item.kind in ("text", "multiline", "combo", "list")
        and (id(item) in touched or need or _needs_appearance(item))
    ]
    write_appearances(pdf, stale)
    for item in fields:
        if item.kind in ("checkbox", "radio"):
            _ensure_button_appearance(pdf, item, widget_exports(item))
    if form is not None and "/NeedAppearances" in form:
        del form["/NeedAppearances"]
    return removed


def _guard_signatures(pdf: pikepdf.Pdf, allow: bool) -> int:
    signed = count_signatures(pdf)
    if signed and not allow:
        raise PdfToolError(SIGNED)
    return signed


def flatten_pdf(
    source: Source,
    *,
    flatten_all: bool = False,
    allow_breaking_signatures: bool = False,
    spool: bool = False,
):
    """Flatten the form fields (and, with ``flatten_all``, every annotation with an appearance)."""
    with engine.open_pdf(source) as pdf:
        fields = [item for item in collect_fields(pdf) if item.kind != "button"]
        state = xfa_state(pdf)
        if state == "only":
            raise PdfToolError(XFA_ONLY)
        has_annots = flatten_all and any("/Annots" in page.obj for page in pdf.pages)
        if not fields and not has_annots:
            raise PdfToolError(NO_FLATTEN)
        signed = _guard_signatures(pdf, allow_breaking_signatures)
        xfa_removed = _prepare(pdf, collect_fields(pdf))
        _flatten_document(pdf, flatten_all)
        result = engine.save_pdf(pdf, spool=spool)
    return result, {
        "filled": 0, "flattened": True, "fields": len(fields), "xfa_removed": xfa_removed,
        "signatures": signed, "missing_required": [], "skipped_readonly": [],
    }


# ───────────── Fill ─────────────

def fill_form(
    source: Source,
    values: str | dict | None,
    *,
    flatten: bool = False,
    flatten_all: bool = False,
    allow_breaking_signatures: bool = False,
    check_required: bool = False,
    spool: bool = False,
):
    """Set ``values`` ({field name: value}); returns ``(result, report)``."""
    data = parse_values(values)
    if not data and not flatten:
        raise PdfToolError(INVALID_VALUES)
    with engine.open_pdf(source) as pdf:
        fields = collect_fields(pdf)
        state = xfa_state(pdf, fields)
        if state == "only":
            raise PdfToolError(XFA_ONLY)
        usable = [item for item in fields if item.kind not in ("button", "unknown")]
        if not usable:
            raise PdfToolError(NO_FORM)
        signed = _guard_signatures(pdf, allow_breaking_signatures)
        by_name = {item.name: item for item in usable}
        changed: list[FormField] = []
        skipped: list[str] = []
        for name, value in data.items():
            item = by_name.get(name)
            if item is None:
                raise PdfToolError(f"Form alanı bulunamadı: {name}")
            if item.kind == "signature" or item.readonly:
                skipped.append(name)
                continue
            if item.kind in ("checkbox", "radio"):
                _set_button(pdf, item, value)
            elif item.kind in ("text", "multiline"):
                _set_text(item, value)
            else:
                _set_choice(item, value)
            changed.append(item)
        missing = [
            item.name for item in usable
            if item.required and not item.readonly and item.kind != "signature"
            and _is_empty(item, current_value(item))
        ]
        if missing and check_required:
            raise PdfToolError("Zorunlu alanlar boş: " + ", ".join(missing[:20]))
        # regenerate: every touched text/choice field, plus those lacking an appearance
        touched = {id(item) for item in changed if item.kind not in ("checkbox", "radio")}
        xfa_removed = _prepare(pdf, usable, touched)
        if flatten:
            _flatten_document(pdf, flatten_all)
        result = engine.save_pdf(pdf, spool=spool)
    return result, {
        "filled": len(changed), "flattened": flatten, "fields": len(usable),
        "xfa_removed": xfa_removed, "signatures": signed, "missing_required": missing,
        "skipped_readonly": skipped,
    }
