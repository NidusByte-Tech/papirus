"""Per-page work of PDF -> PowerPoint, run by ``workers`` (child processes or inline).

Pages are turned into plain data and PNG files in ``out_dir`` (never big byte strings), the
slides are assembled by ``pptx_service`` in the main process.

Editable pages (see ``pptx_service`` for the overview): PDFium removes the page's top-level text
objects (and images, and simple vector paths) from its in-memory copy of the page, so that

* images are cut out of a render that has no text and become pictures,
* what is left (curves, shadings, forms, ...) is rendered as the background picture, if any,
* text, simple rectangles and straight lines come from pdfplumber as real shapes.
"""

from __future__ import annotations

import os
import re
from io import BytesIO

MAX_SHAPES = 400
SPAN_GAP = 2.0  # a gap wider than this many font sizes starts a new text box
FULL_PAGE = 0.8  # an image covering this much of the page marks a scan

_SUBSET = re.compile(r"^[A-Z]{6}\+")
_STYLE = re.compile(
    r"[-,\s]*(bold|italic|oblique|regular|roman|semibold|light|medium|black|condensed)+$",
    re.IGNORECASE,
)
_FOUNDRY = re.compile(r"(?<=[a-z])(PSMT|MT|PS)$")


def _save(image, path: str) -> None:
    image.save(path, format="PNG", compress_level=3)


def _render(page, dpi: int):
    bitmap = page.render(scale=dpi / 72.0, draw_annots=True)
    try:
        return bitmap.to_pil().convert("RGB")
    finally:
        bitmap.close()


def fidelity_pages(
    indexes: list[int], source: bytes | str, dpi: int, out_dir: str, notes: bool = False
):
    """Render pages as slide pictures. Returns ``(index, width, height, png path, text)``."""
    import pdfplumber
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(source)
    found = []
    plumber = None
    if notes:
        plumber = pdfplumber.open(BytesIO(source) if isinstance(source, bytes) else source)
    try:
        for index in indexes:
            page = pdf[index]
            try:
                width, height = page.get_size()
                path = os.path.join(out_dir, f"page-{index + 1}.png")
                _save(_render(page, dpi), path)
            finally:
                page.close()
            text = ""
            if plumber is not None:
                try:
                    text = plumber.pages[index].extract_text() or ""
                except Exception:
                    text = ""
            found.append((index, float(width), float(height), path, text))
    finally:
        if plumber is not None:
            plumber.close()
        pdf.close()
    return found


# ───────────── Editable pages ─────────────

def _family(fontname: str) -> tuple[str, bool, bool]:
    name = _SUBSET.sub("", fontname or "")
    lower = name.lower()
    bold = "bold" in lower or "black" in lower or "heavy" in lower
    italic = "italic" in lower or "oblique" in lower
    base = _STYLE.sub("", _FOUNDRY.sub("", _STYLE.sub("", name))).strip(" -,") or "Arial"
    base = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", base) if " " not in base else base
    table = {"helvetica": "Arial", "times": "Times New Roman", "times roman": "Times New Roman",
             "courier": "Courier New", "symbol": "Symbol"}
    return table.get(base.lower(), base)[:60], bold, italic


def _rgb(color) -> tuple[int, int, int] | None:
    try:
        values = [float(item) for item in color]
    except (TypeError, ValueError):
        return None
    if len(values) == 1:
        values = values * 3
    elif len(values) == 4:
        c, m, y, k = values
        values = [(1 - c) * (1 - k), (1 - m) * (1 - k), (1 - y) * (1 - k)]
    if len(values) != 3:
        return None
    return tuple(max(0, min(255, round(value * 255))) for value in values)


def _lines_to_blocks(words: list[dict]) -> list[dict]:
    """Words -> text blocks: runs on one line (split at wide gaps), stacked into paragraphs."""
    segments: list[dict] = []
    for word in sorted(words, key=lambda item: (round(item["top"] / 2), item["x0"])):
        size = float(word.get("size") or 10)
        placed = False
        for segment in reversed(segments[-12:]):
            same_line = abs(segment["top"] - word["top"]) <= 0.45 * max(size, segment["size"])
            gap = word["x0"] - segment["x1"]
            if same_line and -2 <= gap <= SPAN_GAP * size:
                segment["runs"].append((word, gap > 0.05 * size))
                segment["x1"] = max(segment["x1"], word["x1"])
                segment["bottom"] = max(segment["bottom"], word["bottom"])
                placed = True
                break
        if not placed:
            segments.append({
                "top": word["top"], "bottom": word["bottom"], "x0": word["x0"],
                "x1": word["x1"], "size": size, "runs": [(word, False)],
            })
    segments.sort(key=lambda item: (item["x0"] // 1, item["top"]))
    blocks: list[dict] = []
    for segment in sorted(segments, key=lambda item: (item["top"], item["x0"])):
        target = None
        for block in reversed(blocks[-20:]):
            last = block["lines"][-1]
            pitch = segment["top"] - last["top"]
            if (
                abs(segment["x0"] - block["x0"]) <= 2.5
                and 0.8 * segment["size"] <= pitch <= 2.3 * segment["size"]
                and abs(segment["size"] - last["size"]) <= 0.12 * last["size"]
                and (
                    len(block["lines"]) == 1
                    or abs(pitch - block["pitch"]) <= 0.25 * block["pitch"]
                )
            ):
                target = block
                break
        if target is None:
            blocks.append({"x0": segment["x0"], "lines": [segment], "pitch": 0.0})
        else:
            target["pitch"] = segment["top"] - target["lines"][-1]["top"]
            target["lines"].append(segment)
    result = []
    for block in blocks:
        lines = []
        for segment in block["lines"]:
            runs = []
            for word, spaced in segment["runs"]:
                family, bold, italic = _family(word.get("fontname", ""))
                text = (" " if spaced and runs else "") + word["text"]
                color = _rgb(word.get("non_stroking_color"))
                style = (family, bold, italic, round(float(word.get("size") or 10), 1), color)
                if runs and runs[-1]["style"] == style:
                    runs[-1]["text"] += text
                else:
                    runs.append({
                        "text": text, "style": style, "font": family, "bold": bold,
                        "italic": italic, "size": style[3], "color": color,
                    })
            for run in runs:
                run.pop("style")
            lines.append({"top": segment["top"], "bottom": segment["bottom"], "runs": runs,
                          "x1": segment["x1"], "size": segment["size"]})
        result.append({
            "x0": block["x0"], "x1": max(line["x1"] for line in lines), "pitch": block["pitch"],
            "lines": lines,
        })
    return result


def _shapes(plumber_page, width: float, height: float) -> list[dict]:
    shapes: list[dict] = []
    for rect in plumber_page.rects:
        w, h = rect["x1"] - rect["x0"], rect["bottom"] - rect["top"]
        fill = (_rgb(rect.get("non_stroking_color")) or (0, 0, 0)) if rect.get("fill") else None
        line = (_rgb(rect.get("stroking_color")) or (0, 0, 0)) if rect.get("stroke") else None
        if fill is None and line is None:
            continue
        if w >= width * 0.95 and h >= height * 0.95 and fill in {(255, 255, 255), None}:
            continue  # the paper itself
        shapes.append({
            "kind": "rect", "x0": rect["x0"], "top": rect["top"], "w": w, "h": h,
            "fill": fill, "line": line, "weight": float(rect.get("linewidth") or 0.5),
        })
    for line in plumber_page.lines:
        points = line.get("pts") or [(line["x0"], line["top"]), (line["x1"], line["bottom"])]
        (x0, y0), (x1, y1) = points[0], points[-1]
        shapes.append({
            "kind": "line", "x0": x0, "y0": y0, "x1": x1, "y1": y1,
            "line": _rgb(line.get("stroking_color")) or (0, 0, 0),
            "weight": float(line.get("linewidth") or 0.5),
        })
    return shapes


def _blank(image) -> bool:
    return image.convert("L").resize((64, 64)).getextrema()[0] >= 250


def editable_pages(
    indexes: list[int], source: bytes | str, dpi: int, out_dir: str, notes: bool = False
):
    """Slide content of pages. Returns one dict per page (see ``pptx_service``)."""
    import pdfplumber
    import pypdfium2 as pdfium
    from pypdfium2 import raw

    stream = BytesIO(source) if isinstance(source, bytes) else source
    pdf = pdfium.PdfDocument(source)
    found = []
    try:
        with pdfplumber.open(stream) as plumber:
            for index in indexes:
                found.append(
                    _editable_page(pdf, plumber.pages[index], index, dpi, out_dir, notes, raw)
                )
    finally:
        pdf.close()
    return found


def _editable_page(pdf, plumber_page, index: int, dpi: int, out_dir: str, notes: bool, raw):
    page = pdf[index]
    scale = dpi / 72.0
    try:
        width, height = (float(value) for value in page.get_size())
        try:
            words = plumber_page.extract_words(
                use_text_flow=True, keep_blank_chars=False,
                extra_attrs=["fontname", "size", "non_stroking_color"],
            )
            text = (plumber_page.extract_text() or "") if notes else ""
        except Exception:
            words, text = [], ""
        left, top = float(plumber_page.bbox[0]), float(plumber_page.bbox[1])
        for word in words:
            word["x0"] -= left
            word["x1"] -= left
            word["top"] -= top
            word["bottom"] -= top
        images = [
            dict(x0=im["x0"] - left, top=im["top"] - top, x1=im["x1"] - left,
                 bottom=im["bottom"] - top)
            for im in plumber_page.images
        ]
        objects = list(page.get_objects(max_depth=15))
        nested_text = any(o.type == raw.FPDF_PAGEOBJ_TEXT and o.level > 0 for o in objects)
        scanned = any(
            (i["x1"] - i["x0"]) * (i["bottom"] - i["top"]) >= FULL_PAGE * width * height
            for i in images
        )
        sideways = any(not char.get("upright", True) for char in plumber_page.chars)
        data = {"index": index, "width": width, "height": height, "text": text,
                "background": None, "images": [], "shapes": [], "blocks": []}
        if scanned or sideways or nested_text or not words:
            # Not safely separable: the whole page is one picture (text only goes to the notes).
            path = os.path.join(out_dir, f"page-{index + 1}.png")
            _save(_render(page, dpi), path)
            data["background"] = path
            return data

        top_level = [o for o in objects if o.level == 0]
        for obj in top_level:
            if obj.type == raw.FPDF_PAGEOBJ_TEXT:
                page.remove_obj(obj)
        textless = _render(page, dpi) if images else None
        for number, box in enumerate(images):
            crop = tuple(
                max(0, round(v * scale))
                for v in (box["x0"], box["top"], box["x1"], box["bottom"])
            )
            if textless is None or crop[2] - crop[0] < 2 or crop[3] - crop[1] < 2:
                continue
            path = os.path.join(out_dir, f"page-{index + 1}-image-{number}.png")
            _save(textless.crop(crop), path)
            data["images"].append({
                "x0": box["x0"], "top": box["top"], "w": box["x1"] - box["x0"],
                "h": box["bottom"] - box["top"], "path": path,
            })
        kinds = {o.type for o in top_level}
        simple = (
            not plumber_page.curves
            and not kinds & {raw.FPDF_PAGEOBJ_SHADING, raw.FPDF_PAGEOBJ_FORM}
            and len(plumber_page.rects) + len(plumber_page.lines) <= MAX_SHAPES
        )
        images_placed = bool(images) and len(data["images"]) == len(images)
        for obj in top_level:
            drop_image = obj.type == raw.FPDF_PAGEOBJ_IMAGE and images_placed
            drop_path = obj.type == raw.FPDF_PAGEOBJ_PATH and simple
            if drop_image or drop_path:
                page.remove_obj(obj)
        if simple:
            data["shapes"] = _shapes(plumber_page, width, height)
            for shape in data["shapes"]:
                if shape["kind"] == "rect":
                    shape["x0"] -= left
                    shape["top"] -= top
                else:
                    shape["x0"] -= left
                    shape["x1"] -= left
                    shape["y0"] -= top
                    shape["y1"] -= top
        background = _render(page, dpi)
        if not _blank(background):
            path = os.path.join(out_dir, f"page-{index + 1}-background.png")
            _save(background, path)
            data["background"] = path
        data["blocks"] = _lines_to_blocks(words)
        return data
    finally:
        page.close()
