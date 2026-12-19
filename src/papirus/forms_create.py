"""Create and edit AcroForm fields (roadmap #32).

``create_form`` takes field specifications drawn on the page editor (displayed points, see
``editor_core``) and writes real AcroForm fields with widgets and appearance streams:

* ``text`` / ``multiline`` / ``date`` (a text field; the date format is only a hint in /TU and a
  private ``/PavFormat`` key - no JavaScript), ``checkbox``, ``radio`` (one parent field, one
  widget per option, each with its export value), ``combo`` / ``list`` (/Opt), ``signature`` (an
  empty /Sig field for the Digital signature tool).
* /DA with the ``/Helv`` font of /AcroForm /DR, /NeedAppearances false, real /AP /N streams (text
  and choice: ``forms_service.write_appearances``, which embeds the Unicode font when the value
  needs it; buttons: on/off states drawn here).
* Existing fields can be deleted (``delete``), moved / resized (a spec with ``replace`` and
  ``geometry_only``) or rewritten (a spec with ``replace``: the old field is removed first, so the
  name may change).

A file with digital signatures is refused unless ``allow_breaking_signatures``; XFA-only forms are
refused, a hybrid form loses its stale /XFA entry. Field names are unique, without dots.
"""

from __future__ import annotations

import pikepdf

from . import engine
from .annotate_service import ensure_helvetica, parse_json
from .editor_core import (
    INVALID_ITEMS,
    clean_rect,
    color,
    form_xobject,
    frame_of,
    number,
    rg,
    to_user_rect,
)
from .errors import PdfToolError
from .forms_core import (
    FF_COMBO,
    FF_EDIT,
    FF_MULTILINE,
    FF_MULTISELECT,
    FF_RADIO,
    FF_READONLY,
    FF_REQUIRED,
    FormField,
    acroform,
    collect_fields,
    default_appearance,
    inherited,
    text_of,
    widget_pages,
    xfa_state,
)
from .forms_service import (
    SIGNED,
    XFA_ONLY,
    list_fields,
    write_appearances,
)
from .sign_visual import count_signatures
from .spool import Source

FF_NO_TOGGLE_OFF = 1 << 14
FIELD_TYPES = {"text", "multiline", "date", "checkbox", "radio", "combo", "list", "signature"}
MAX_FIELDS = 2000
MAX_NAME = 120
MAX_OPTIONS = 500
MAX_WIDGETS = 200
MAX_TEXT = 20_000
DATE_FORMATS = {"dd.mm.yyyy", "dd/mm/yyyy", "mm/dd/yyyy", "yyyy-mm-dd"}
NO_NAME = "Alan adı boş olamaz."
BAD_NAME = "Geçersiz alan adı (nokta ve denetim karakterleri kullanılamaz): {name}"
DUPLICATE = "Bu alan adı zaten kullanılıyor: {name}"
NOT_FOUND = "Form alanı bulunamadı: {name}"
BAD_EXPORT = "Geçersiz veya yinelenen seçenek değeri: {name}"
BAD_VALUE = "{name} alanının varsayılan değeri geçersiz."
NOTHING = "Kaydedilecek bir form değişikliği yok."


# ───────────── Describing existing fields ─────────────

def _hex(value) -> str | None:
    try:
        parts = [float(entry) for entry in value]
    except (TypeError, ValueError, pikepdf.PdfError):
        return None
    if len(parts) == 1:
        parts *= 3
    if len(parts) != 3:
        return None
    return "#" + "".join(f"{round(min(max(p, 0.0), 1.0) * 255):02x}" for p in parts)


def describe_fields(source: Source) -> dict:
    """``forms_service.list_fields`` plus what the editor needs to edit a field: tooltip, font
    size, alignment, colours and the date format of fields made by this tool."""
    listing = list_fields(source)
    with engine.open_pdf(source) as pdf:
        by_name = {item.name: item for item in collect_fields(pdf)}
        for record in listing["fields"]:
            item = by_name.get(record["name"])
            if item is None:
                continue
            node = item.node
            widget = item.widgets[0] if item.widgets else node
            mk = widget.get("/MK", {}) if "/MK" in widget else {}
            info = default_appearance(pdf, item)
            tooltip = inherited(node, "/TU")
            record["tooltip"] = text_of(tooltip) if tooltip is not None else ""
            record["font_size"] = info["size"]
            record["text_color"] = _hex(info["color"])
            try:
                record["align"] = int(inherited(node, "/Q") or 0)
            except (TypeError, ValueError, pikepdf.PdfError):
                record["align"] = 0
            record["border"] = _hex(mk.get("/BC", [])) if "/BC" in mk else None
            record["background"] = _hex(mk.get("/BG", [])) if "/BG" in mk else None
            try:
                record["border_width"] = float(widget["/BS"]["/W"]) if "/BS" in widget else 1.0
            except (KeyError, TypeError, ValueError, pikepdf.PdfError):
                record["border_width"] = 1.0
            hint = node.get("/PavFormat")
            if hint is not None and record["type"] == "text":
                record["type"] = "date"
                record["format"] = text_of(hint)
    return listing


# ───────────── Specification ─────────────

def _name(value) -> str:
    if not isinstance(value, str):
        raise PdfToolError(NO_NAME)
    name = value.strip()
    if not name:
        raise PdfToolError(NO_NAME)
    if len(name) > MAX_NAME or "." in name or any(ord(ch) < 32 or ord(ch) == 127 for ch in name):
        raise PdfToolError(BAD_NAME.format(name=name[:40]))
    return name


def _text(value, limit: int = MAX_TEXT) -> str:
    if value is None:
        return ""
    if not isinstance(value, str) or len(value) > limit:
        raise PdfToolError(INVALID_ITEMS)
    return value.replace("\x00", "")


def _export(value, taken: set[str], fallback: str) -> str:
    name = _text(value, 64).strip() if value not in (None, "") else fallback
    if not name or name == "Off" or name in taken:
        raise PdfToolError(BAD_EXPORT.format(name=(name or "?")[:40]))
    taken.add(name)
    return name


def _options(raw) -> list[tuple[str, str]]:
    if not isinstance(raw, list) or len(raw) > MAX_OPTIONS:
        raise PdfToolError(INVALID_ITEMS)
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for entry in raw:
        if isinstance(entry, str):
            value, label = entry, entry
        elif isinstance(entry, dict):
            value = _text(entry.get("value"), 200)
            label = _text(entry.get("label"), 200) or value
        else:
            raise PdfToolError(INVALID_ITEMS)
        if not value.strip() or value in seen:
            continue
        seen.add(value)
        out.append((value, label))
    return out


def _da(font_size: float, text_color) -> str:
    return f"/Helv {font_size:g} Tf {rg(text_color)}"


# ───────────── Button appearances ─────────────

def _circle(cx: float, cy: float, radius: float) -> str:
    k = 0.5523 * radius
    r = radius
    points = [
        (cx + r, cy), (cx + r, cy + k, cx + k, cy + r, cx, cy + r),
        (cx - k, cy + r, cx - r, cy + k, cx - r, cy),
        (cx - r, cy - k, cx - k, cy - r, cx, cy - r),
        (cx + k, cy - r, cx + r, cy - k, cx + r, cy),
    ]
    out = f"{points[0][0]:.3f} {points[0][1]:.3f} m "
    for curve in points[1:]:
        out += " ".join(f"{v:.3f}" for v in curve) + " c "
    return out + "h"


def _button_content(width, height, radio, background, border, border_width, on) -> str:
    out = ["q"]
    cx, cy = width / 2, height / 2
    radius = max(min(width, height) / 2 - border_width / 2, 0.5)
    if background is not None:
        out.append(rg(background))
        out.append(f"{_circle(cx, cy, radius)} f" if radio
                   else f"0 0 {width:.3f} {height:.3f} re f")
    if border is not None and border_width > 0:
        out.append(f"{rg(border, stroke=True)} {border_width:.3f} w")
        out.append(f"{_circle(cx, cy, radius)} S" if radio else
                   f"{border_width / 2:.3f} {border_width / 2:.3f} "
                   f"{width - border_width:.3f} {height - border_width:.3f} re S")
    if on:
        if radio:
            out.append(f"0 g {_circle(cx, cy, max(min(width, height) * 0.22, 0.8))} f")
        else:
            stroke = max(1.0, min(width, height) * 0.12)
            out.append(
                f"0 G {stroke:.3f} w 1 J 1 j {width * 0.2:.3f} {height * 0.5:.3f} m "
                f"{width * 0.42:.3f} {height * 0.22:.3f} l "
                f"{width * 0.8:.3f} {height * 0.78:.3f} l S"
            )
    out.append("Q")
    return "\n".join(out)


def _button_ap(pdf, width, height, export, radio, background, border, border_width, rotation=0):
    """On / Off appearances drawn upright in the displayed ``width`` x ``height`` frame."""
    on = form_xobject(pdf, _button_content(width, height, radio, background, border,
                                           border_width, True), width, height, rotation)
    off = form_xobject(pdf, _button_content(width, height, radio, background, border,
                                            border_width, False), width, height, rotation)
    return pikepdf.Dictionary(N=pikepdf.Dictionary({
        "/" + export: pdf.make_indirect(on), "/Off": pdf.make_indirect(off)}))


def _signature_ap(pdf, width, height, background, border, border_width, rotation=0):
    out = ["q", rg(background if background is not None else (0.91, 0.94, 0.99)),
           f"0 0 {width:.3f} {height:.3f} re f"]
    if border_width > 0:
        stroke = border if border is not None else (0.36, 0.48, 0.84)
        out.append(f"{rg(stroke, stroke=True)} {border_width:.3f} w [3 2] 0 d "
                   f"{border_width / 2:.3f} {border_width / 2:.3f} "
                   f"{width - border_width:.3f} {height - border_width:.3f} re S")
    out.append("Q")
    form = form_xobject(pdf, "\n".join(out), width, height, rotation)
    return pikepdf.Dictionary(N=pdf.make_indirect(form))


# ───────────── Removing and moving ─────────────

def _same(first, second) -> bool:
    return first.objgen != (0, 0) and first.objgen == second.objgen


def _remove_field(pdf: pikepdf.Pdf, item: FormField) -> None:
    widgets = list(item.widgets)
    for page in pdf.pages:
        annots = page.obj.get("/Annots")
        if not isinstance(annots, pikepdf.Array):
            continue
        keep = [a for a in annots if not any(_same(a, w) for w in widgets)]
        if len(keep) != len(annots):
            page.obj["/Annots"] = pikepdf.Array(keep)
    node = item.node
    for _ in range(40):  # detach the field (and parents that become empty) from the tree
        parent = node.get("/Parent")
        container = parent.get("/Kids") if isinstance(parent, pikepdf.Dictionary) else None
        if container is None:
            form = acroform(pdf)
            fields = form.get("/Fields") if form is not None else None
            if isinstance(fields, pikepdf.Array):
                form["/Fields"] = pikepdf.Array([f for f in fields if not _same(f, node)])
            break
        parent["/Kids"] = pikepdf.Array([k for k in container if not _same(k, node)])
        if len(parent["/Kids"]):
            break
        node = parent


def _move_field(pdf: pikepdf.Pdf, item: FormField, spec: dict) -> None:
    placements = spec.get("widgets")
    if not isinstance(placements, list) or len(placements) != len(item.widgets):
        raise PdfToolError(INVALID_ITEMS)
    pages = widget_pages(pdf)
    for widget, place in zip(item.widgets, placements, strict=True):
        if not isinstance(place, dict):
            raise PdfToolError(INVALID_ITEMS)
        page, box, rotation, size = frame_of(pdf, place.get("page"))
        display = clean_rect(place.get("rect"), size, 4.0)
        rect = to_user_rect(box, rotation, display)
        widget["/Rect"] = pikepdf.Array([round(v, 3) for v in rect])
        _set_rotation(widget, rotation)
        old_index = pages.get(widget.objgen) if widget.objgen != (0, 0) else None
        if old_index != place["page"] - 1:
            if old_index is not None:
                old = pdf.pages[old_index].obj
                old["/Annots"] = pikepdf.Array(
                    [a for a in old["/Annots"] if not _same(a, widget)])
            if "/Annots" not in page.obj:
                page.obj["/Annots"] = pikepdf.Array()
            page.obj["/Annots"].append(widget)
            widget["/P"] = page.obj
        width, height = display[2] - display[0], display[3] - display[1]
        if item.kind in ("checkbox", "radio"):
            _rebuild_button(pdf, item, widget, width, height, rotation)
        if item.kind == "signature":
            widget["/AP"] = _signature_ap(pdf, width, height, None, None, 1.0, rotation)
        if item.kind in ("text", "multiline", "combo", "list") and "/AP" in widget:
            del widget["/AP"]  # redrawn at the new size below


def _set_rotation(widget, rotation: int) -> None:
    """/MK /R turns a widget's appearance with the page, so text stays upright when displayed."""
    if rotation:
        if "/MK" not in widget:
            widget["/MK"] = pikepdf.Dictionary()
        widget["/MK"]["/R"] = rotation
    elif "/MK" in widget and "/R" in widget["/MK"]:
        del widget["/MK"]["/R"]


def _rebuild_button(pdf, item: FormField, widget, width, height, rotation) -> None:
    from .forms_core import on_state  # noqa: PLC0415

    export = on_state(widget) or ("Yes" if item.kind == "checkbox" else "Choice")
    mk = widget.get("/MK", {}) if "/MK" in widget else {}
    background = _rgb(mk.get("/BG")) if "/BG" in mk else None
    border = _rgb(mk.get("/BC")) if "/BC" in mk else None
    try:
        border_width = float(widget["/BS"]["/W"]) if "/BS" in widget else 1.0
    except (KeyError, TypeError, ValueError, pikepdf.PdfError):
        border_width = 1.0
    widget["/AP"] = _button_ap(
        pdf, width, height, export, item.kind == "radio", background, border, border_width,
        rotation,
    )


def _rgb(value):
    try:
        parts = [float(v) for v in value]
    except (TypeError, ValueError, pikepdf.PdfError):
        return None
    return tuple(parts) if len(parts) == 3 else (tuple(parts * 3) if len(parts) == 1 else None)


# ───────────── Creating ─────────────

def _new_widget(page, rect_user, common: dict, rotation: int = 0) -> pikepdf.Dictionary:
    widget = pikepdf.Dictionary(
        Type=pikepdf.Name.Annot, Subtype=pikepdf.Name.Widget,
        Rect=pikepdf.Array([round(v, 3) for v in rect_user]), F=4, P=page.obj,
    )
    mk = pikepdf.Dictionary()
    if common["border"] is not None:
        mk["/BC"] = pikepdf.Array([round(v, 4) for v in common["border"]])
    if common["background"] is not None:
        mk["/BG"] = pikepdf.Array([round(v, 4) for v in common["background"]])
    if len(mk):
        widget["/MK"] = mk
    widget["/BS"] = pikepdf.Dictionary(
        W=round(common["border_width"], 3), S=pikepdf.Name.S)
    _set_rotation(widget, rotation)
    return widget


def _common(spec: dict) -> dict:
    border = color(spec.get("border"), color("#6b7280") if "border" not in spec else None)
    background = color(spec.get("background"))
    return {
        "border": border,
        "background": background,
        "border_width": number(spec.get("border_width"), 1.0 if border is not None else 0.0, 0, 10),
        "tooltip": _text(spec.get("tooltip"), 500),
        "required": bool(spec.get("required")),
        "readonly": bool(spec.get("readonly")),
    }


def _flags(common: dict, extra: int = 0) -> int:
    return extra | (FF_REQUIRED if common["required"] else 0) \
        | (FF_READONLY if common["readonly"] else 0)


def _attach(page, widget) -> None:
    if "/Annots" not in page.obj or not isinstance(page.obj["/Annots"], pikepdf.Array):
        page.obj["/Annots"] = pikepdf.Array()
    page.obj["/Annots"].append(widget)


def _place(pdf, spec_widget):
    """``(page, displayed rect, user rect, page rotation)`` of one widget placement."""
    page, box, rotation, size = frame_of(pdf, spec_widget.get("page"))
    rect = clean_rect(spec_widget.get("rect"), size, 6.0)
    return page, rect, to_user_rect(box, rotation, rect), rotation


def create_field(pdf: pikepdf.Pdf, form: pikepdf.Dictionary, spec: dict) -> str:
    """Create one field from ``spec``; returns its name."""
    if not isinstance(spec, dict) or spec.get("type") not in FIELD_TYPES:
        raise PdfToolError(INVALID_ITEMS)
    kind = spec["type"]
    name = _name(spec.get("name"))
    common = _common(spec)
    places = spec.get("widgets")
    if not isinstance(places, list) or not places or len(places) > MAX_WIDGETS \
            or (kind != "radio" and len(places) != 1):
        raise PdfToolError(INVALID_ITEMS)
    font_size = number(spec.get("font_size"), 0.0, 0.0, 200.0)
    text_color = color(spec.get("text_color"), (0.0, 0.0, 0.0))
    align = int(number(spec.get("align"), 0, 0, 2))
    tooltip = common["tooltip"]
    if kind == "date":
        fmt = spec.get("format") or "dd.mm.yyyy"
        if fmt not in DATE_FORMATS:
            raise PdfToolError(INVALID_ITEMS)
        tooltip = tooltip or fmt
    field = pikepdf.Dictionary(T=pikepdf.String(name))
    if tooltip:
        field["/TU"] = pikepdf.String(tooltip)

    if kind in ("text", "multiline", "date"):
        page, display, user, turn = _place(pdf, places[0])
        widget = _new_widget(page, user, common, turn)
        widget.update(field)
        widget["/FT"] = pikepdf.Name.Tx
        widget["/Ff"] = _flags(common, FF_MULTILINE if kind == "multiline" else 0)
        widget["/DA"] = pikepdf.String(_da(font_size, text_color))
        widget["/Q"] = align
        limit = int(number(spec.get("max_length"), 0, 0, 100_000))
        if limit:
            widget["/MaxLen"] = limit
        value = _text(spec.get("value"))
        if limit and len(value) > limit:
            raise PdfToolError(BAD_VALUE.format(name=name))
        if kind != "multiline":
            value = value.replace("\r", " ").replace("\n", " ")
        if value:
            widget["/V"] = pikepdf.String(value)
            widget["/DV"] = pikepdf.String(value)
        if kind == "date":
            widget["/PavFormat"] = pikepdf.String(fmt)
        nodes = [widget]
    elif kind == "checkbox":
        page, display, user, turn = _place(pdf, places[0])
        export = _export(spec.get("export"), set(), "Yes")
        widget = _new_widget(page, user, common, turn)
        widget.update(field)
        widget["/FT"] = pikepdf.Name.Btn
        widget["/Ff"] = _flags(common)
        widget["/AP"] = _button_ap(
            pdf, display[2] - display[0], display[3] - display[1], export, False,
            common["background"], common["border"], common["border_width"], turn)
        checked = bool(spec.get("value"))
        widget["/V"] = pikepdf.Name("/" + export if checked else "/Off")
        widget["/AS"] = widget["/V"]
        widget["/DV"] = widget["/V"]
        nodes = [widget]
    elif kind == "radio":
        parent = pikepdf.Dictionary(field)
        parent["/FT"] = pikepdf.Name.Btn
        parent["/Ff"] = _flags(common, FF_RADIO | FF_NO_TOGGLE_OFF)
        taken: set[str] = set()
        chosen = _text(spec.get("value"), 64)
        parent = pdf.make_indirect(parent)
        kids = []
        for number_, place in enumerate(places, start=1):
            if not isinstance(place, dict):
                raise PdfToolError(INVALID_ITEMS)
            page, display, user, turn = _place(pdf, place)
            export = _export(place.get("export"), taken, f"Choice{number_}")
            widget = _new_widget(page, user, common, turn)
            widget["/Parent"] = parent
            widget["/AP"] = _button_ap(
                pdf, display[2] - display[0], display[3] - display[1], export, True,
                common["background"], common["border"], common["border_width"], turn)
            widget["/AS"] = pikepdf.Name("/" + export if chosen == export else "/Off")
            widget = pdf.make_indirect(widget)
            _attach(page, widget)
            kids.append(widget)
        if chosen and chosen not in taken:
            raise PdfToolError(BAD_VALUE.format(name=name))
        parent["/Kids"] = pikepdf.Array(kids)
        parent["/V"] = pikepdf.Name("/" + chosen if chosen else "/Off")
        parent["/DV"] = parent["/V"]
        form["/Fields"].append(parent)
        return name
    elif kind in ("combo", "list"):
        page, display, user, turn = _place(pdf, places[0])
        options = _options(spec.get("options"))
        if not options:
            raise PdfToolError(INVALID_ITEMS)
        widget = _new_widget(page, user, common, turn)
        widget.update(field)
        widget["/FT"] = pikepdf.Name.Ch
        extra = (FF_COMBO | (FF_EDIT if spec.get("editable") else 0)) if kind == "combo" \
            else (FF_MULTISELECT if spec.get("multiple") else 0)
        widget["/Ff"] = _flags(common, extra)
        widget["/DA"] = pikepdf.String(_da(font_size, text_color))
        widget["/Q"] = align
        widget["/Opt"] = pikepdf.Array([
            pikepdf.String(v) if v == label else pikepdf.Array(
                [pikepdf.String(v), pikepdf.String(label)]) for v, label in options])
        raw = spec.get("value")
        chosen = [str(v) for v in raw] if isinstance(raw, list) else (
            [] if raw in (None, "") else [str(raw)])
        known = [v for v, _label in options]
        if (kind == "list" or not spec.get("editable")) and any(v not in known for v in chosen):
            raise PdfToolError(BAD_VALUE.format(name=name))
        if chosen:
            if kind == "list" and spec.get("multiple"):
                widget["/V"] = pikepdf.Array([pikepdf.String(v) for v in chosen])
            else:
                widget["/V"] = pikepdf.String(chosen[0])
            widget["/DV"] = widget["/V"]
            if kind == "list":
                widget["/I"] = pikepdf.Array(sorted(known.index(v) for v in chosen if v in known))
        nodes = [widget]
    else:  # signature
        page, display, user, turn = _place(pdf, places[0])
        widget = _new_widget(page, user, common, turn)
        widget.update(field)
        widget["/FT"] = pikepdf.Name.Sig
        widget["/Ff"] = _flags(common)
        widget["/AP"] = _signature_ap(
            pdf, display[2] - display[0], display[3] - display[1],
            common["background"], common["border"], common["border_width"], turn)
        nodes = [widget]

    node = pdf.make_indirect(nodes[0])
    _attach(page, node)
    form["/Fields"].append(node)
    return name


# ───────────── Entry point ─────────────

def _check_names(existing: dict[str, FormField], gone: set[str], specs: list[dict]) -> None:
    taken = {name for name in existing if name not in gone}
    for spec in specs:
        if spec.get("geometry_only"):
            continue
        name = _name(spec.get("name"))
        if name in taken or any(other.startswith(name + ".") for other in taken):
            raise PdfToolError(DUPLICATE.format(name=name[:60]))
        taken.add(name)


def create_form(
    source: Source,
    fields=None,
    delete=None,
    *,
    allow_breaking_signatures: bool = False,
    spool: bool = False,
):
    """Create / edit / delete form fields; returns ``(result, report)``."""
    specs = parse_json(fields, [], MAX_FIELDS)
    removals = parse_json(delete, [], MAX_FIELDS)
    if not isinstance(specs, list) or not isinstance(removals, list) \
            or not all(isinstance(s, dict) for s in specs) \
            or not all(isinstance(n, str) for n in removals):
        raise PdfToolError(INVALID_ITEMS)
    if not specs and not removals:
        raise PdfToolError(NOTHING)
    with engine.open_pdf(source) as pdf:
        if xfa_state(pdf) == "only":
            raise PdfToolError(XFA_ONLY)
        signed = count_signatures(pdf)
        if signed and not allow_breaking_signatures:
            raise PdfToolError(SIGNED)
        existing = {item.name: item for item in collect_fields(pdf)}
        for name in removals:
            if name not in existing:
                raise PdfToolError(NOT_FOUND.format(name=name[:60]))
        replaced = {spec["replace"] for spec in specs
                    if isinstance(spec.get("replace"), str) and not spec.get("geometry_only")}
        for old in [s["replace"] for s in specs if isinstance(s.get("replace"), str)]:
            if old not in existing:
                raise PdfToolError(NOT_FOUND.format(name=old[:60]))
        _check_names(existing, set(removals) | replaced, [
            s for s in specs if not (s.get("geometry_only") and isinstance(s.get("replace"), str))
        ])
        form = ensure_helvetica(pdf)
        if "/XFA" in form:
            del form["/XFA"]
            if "/NeedsRendering" in pdf.Root:
                del pdf.Root["/NeedsRendering"]
        for name in set(removals) | replaced:
            _remove_field(pdf, existing[name])
        created: list[str] = []
        moved: list[FormField] = []
        for spec in specs:
            old = spec.get("replace")
            if spec.get("geometry_only") and isinstance(old, str):
                _move_field(pdf, existing[old], spec)
                moved.append(existing[old])
            else:
                created.append(create_field(pdf, form, spec))
        fresh = [item for item in collect_fields(pdf)
                 if item.name in set(created) | {m.name for m in moved}
                 and item.kind in ("text", "multiline", "combo", "list")]
        write_appearances(pdf, fresh)
        form["/NeedAppearances"] = False
        result = engine.save_pdf(pdf, spool=spool)
    return result, {
        "created": len(created), "moved": len(moved), "deleted": len(set(removals)),
        "replaced": len(replaced), "signatures": signed,
    }

