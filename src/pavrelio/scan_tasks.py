"""Top-level, picklable page tasks of the "Clean up scan" tool, run by ``workers`` (in a child
process for large documents, inline otherwise). Same contract as ``parallel_tasks``: the chunk
of pages comes first, the document is a path (or raw bytes when inline), and every result is
plain data. Heavy imports stay inside the functions.
"""

from __future__ import annotations

import contextlib
import math
import os
from io import BytesIO

# Rendering resolutions.
BLANK_DPI = 50
ORIENT_DPI = 300
ORIENT_MAX_SIDE = 3200
SKEW_SIDE = 1000
MAX_RENDER_SIDE = 7000
MAX_RENDER_PIXELS = 40_000_000
# A scan page: one image covers most of it and nothing else is drawn.
SCAN_COVERAGE = 0.6
MIN_TEXT_CHARS = 20  # a text layer must have this many characters to decide the orientation
TEXT_AGREEMENT = 0.8  # share of characters that must agree on a direction
MAX_OBJECTS = 20000


def orientation_to_apply(orientation: dict | None, minimum: float) -> int:
    """Clockwise rotation (0/90/180/270) to apply for a detected orientation, 0 if unsure."""
    if not orientation or orientation["confidence"] < minimum:
        return 0
    return int(orientation["angle"]) % 360


def _render(page, scale: float, rotation: int = 0, grayscale: bool = True):
    bitmap = page.render(scale=scale, rotation=rotation, grayscale=grayscale, draw_annots=True)
    try:
        return bitmap.to_pil()
    finally:
        bitmap.close()


def _fit_scale(width: float, height: float, dpi: float, max_side: int) -> float:
    scale = dpi / 72.0
    longest = max(width, height, 1.0)
    scale = min(scale, max_side / longest)
    return min(scale, math.sqrt(MAX_RENDER_PIXELS / max(width * height, 1.0)))


def _classify(page) -> dict:
    """Kind of page content: ``scan`` (image only), ``text``, ``vector`` (drawing), ``empty``."""
    width, height = page.get_size()
    area = max(width * height, 1.0)
    counts = {1: 0, 2: 0, 3: 0, 4: 0}
    best, native = 0.0, None
    seen = 0
    for obj in page.get_objects(max_depth=15):
        seen += 1
        if seen > MAX_OBJECTS:
            counts[2] += 1  # a huge drawing: treat as vector
            break
        counts[obj.type] = counts.get(obj.type, 0) + 1
        if obj.type == 3:
            try:
                left, bottom, right, top = obj.get_bounds()
                pixels_w, pixels_h = obj.get_px_size()
            except Exception:
                continue
            covered = max(0.0, right - left) * max(0.0, top - bottom)
            if covered > best and covered > 0:
                best = covered
                native = math.sqrt(pixels_w * pixels_h / covered) * 72.0
    text_chars = 0
    if counts[1]:
        textpage = page.get_textpage()
        try:
            text_chars = len("".join(textpage.get_text_bounded().split()))
        finally:
            textpage.close()
    if counts[1]:
        kind = "text"
    elif counts[2] or counts[4]:
        kind = "vector"
    elif counts[3]:
        kind = "scan" if best / area >= SCAN_COVERAGE else "vector"
    else:
        kind = "empty"
    return {
        "kind": kind,
        "text_chars": text_chars,
        "native_dpi": None if native is None else int(min(600, max(72, round(native)))),
    }


def _open_plumber(source):
    import pdfplumber

    return pdfplumber.open(BytesIO(source) if isinstance(source, bytes) else source)


def text_orientation(plumber_page) -> dict | None:
    """Reading direction of a page's text layer (as displayed: pdfplumber's matrices include
    /Rotate): ``angle`` is the clockwise rotation that makes it upright. None when the layer is
    too small or the directions disagree."""
    votes = {0: 0, 90: 0, 180: 0, 270: 0}
    total = 0
    for char in plumber_page.chars:
        if not char.get("text", "").strip():
            continue
        a, b = char["matrix"][0], char["matrix"][1]
        if a == 0 and b == 0:
            continue
        direction = math.degrees(math.atan2(b, a)) % 360  # pdfplumber's matrix includes /Rotate
        nearest = round(direction / 90) % 4 * 90
        delta = abs((direction - nearest + 180) % 360 - 180)
        total += 1
        if delta <= 10:
            votes[nearest] += 1
    if total < MIN_TEXT_CHARS:
        return None
    angle, count = max(votes.items(), key=lambda item: item[1])
    if count / total < TEXT_AGREEMENT:
        return None
    # Text running at ``angle`` (counter-clockwise from the x axis) turns upright by rotating the
    # page clockwise by the same amount.
    return {"angle": angle, "confidence": 100.0, "source": "text"}


def _ocr_orientation(page, scratch: str | None, index: int, engine) -> dict | None:
    from . import ocr

    width, height = page.get_size()
    image = _render(page, _fit_scale(width, height, ORIENT_DPI, ORIENT_MAX_SIDE))
    path = os.path.join(scratch or os.path.dirname(os.path.abspath(__file__)), f"osd-{index}.png")
    try:
        image.save(path, format="PNG")
        found = ocr.detect_orientation(path, engine)
    finally:
        with contextlib.suppress(OSError):
            os.remove(path)
    if found is None:
        return None
    return {"angle": found[0], "confidence": found[1], "source": "ocr"}


def analyze_pages(indexes: list[int], source: bytes | str, options: dict) -> list[dict]:
    """Detections for pages (0-based ``indexes``).

    ``options``: ``blank`` (bool), ``blank_threshold`` (ink share below which a page is a blank
    candidate), ``orient`` (bool), ``orient_min`` (confidence), ``osd`` (Tesseract available),
    ``deskew`` (bool), ``scratch`` (private folder for the orientation images) and ``protected``
    (page indexes with annotations: never blank, never rasterised).
    """
    import numpy as np
    import pypdfium2 as pdfium

    from . import scan_engine

    engine = None
    if options.get("orient") and options.get("osd"):
        from . import ocr

        engine = ocr.find_tesseract()
    protected = set(options.get("protected", ()))
    plumber = _open_plumber(source) if options.get("orient") else None
    pdf = pdfium.PdfDocument(source)
    results = []
    try:
        for index in indexes:
            result = {
                "index": index, "kind": "vector", "text_chars": 0, "native_dpi": None,
                "ink": None, "orientation": None, "skew": None, "skew_confidence": None,
                "error": None,
            }
            try:
                page = pdf[index]
                try:
                    result.update(_classify(page))
                    width, height = page.get_size()
                    blank_candidate = False
                    if options.get("blank"):
                        gray = np.asarray(
                            _render(page, _fit_scale(width, height, BLANK_DPI, 2000))
                        )
                        result["ink"] = scan_engine.blank_ink_ratio(gray)
                        blank_candidate = (
                            result["ink"] < options.get("blank_threshold", 0.0)
                            and not result["text_chars"] and index not in protected
                        )
                    if not blank_candidate and options.get("orient"):
                        if result["text_chars"] >= MIN_TEXT_CHARS:
                            plumber_page = plumber.pages[index]
                            result["orientation"] = text_orientation(plumber_page)
                            plumber_page.flush_cache()
                        elif result["kind"] == "scan" and engine is not None:
                            result["orientation"] = _ocr_orientation(
                                page, options.get("scratch"), index, engine
                            )
                    if not blank_candidate and options.get("deskew") and result["kind"] == "scan":
                        rotation = orientation_to_apply(
                            result["orientation"], options.get("orient_min", 0.0)
                        ) if options.get("orient") else 0
                        shown = width, height
                        scale = _fit_scale(shown[0], shown[1], 100, SKEW_SIDE)
                        found = scan_engine.estimate_skew(
                            np.asarray(_render(page, scale, rotation))
                        )
                        if found is not None:
                            result["skew"], result["skew_confidence"] = found
                finally:
                    page.close()
            except Exception as exc:  # one broken page must not stop the others
                result["error"] = f"{type(exc).__name__}: {exc}"[:200]
            results.append(result)
    finally:
        pdf.close()
        if plumber is not None:
            plumber.close()
    return results


def _is_neutral(image) -> bool:
    import numpy as np

    sample = np.asarray(image)[::4, ::4].astype(np.int16)
    spread = sample.max(axis=2) - sample.min(axis=2)
    return bool(spread.max() < 10)


def process_pages(
    items: list[tuple[int, int, float, int | None]], source: bytes | str, options: dict
) -> list[tuple]:
    """Re-render scan pages: rotate, deskew, enhance and encode.

    ``items`` are ``(index, clockwise rotation, tilt in degrees, native dpi)``; ``options``:
    ``enhance`` (bool), ``mode`` (color/gray/bw), ``dpi`` (int or None for the original),
    ``despeckle``, ``sharpen``, ``min_tilt``. Returns ``(index, Encoded, width_pt, height_pt,
    dpi, tilt applied, error)`` per page.
    """
    import pypdfium2 as pdfium
    from PIL import Image

    from . import scan_engine

    mode = options.get("mode", "gray")
    enhance = options.get("enhance", False)
    pdf = pdfium.PdfDocument(source)
    results = []
    try:
        for index, rotation, tilt, native in items:
            try:
                page = pdf[index]
                try:
                    width, height = page.get_size()
                    if rotation in (90, 270):
                        width, height = height, width
                    dpi = options.get("dpi") or native or 200
                    scale = _fit_scale(width, height, dpi, MAX_RENDER_SIDE)
                    grayscale = enhance and mode in ("gray", "bw")
                    image = _render(page, scale, rotation, grayscale)
                finally:
                    page.close()
                used_dpi = round(scale * 72)
                applied = 0.0
                if abs(tilt) >= options.get("min_tilt", 0.2):
                    fill = 255 if image.mode == "L" else (255, 255, 255)
                    image = image.rotate(-tilt, resample=Image.Resampling.BICUBIC, fillcolor=fill)
                    applied = tilt
                if enhance:
                    image = scan_engine.enhance_image(
                        image, mode, used_dpi,
                        despeckle=options.get("despeckle", True),
                        sharpen=options.get("sharpen", False),
                    )
                else:
                    image = image.convert("L") if image.mode == "RGB" and _is_neutral(image) \
                        else image.convert("RGB") if image.mode != "L" else image
                encoded = scan_engine.encode_image(image)
                results.append((index, encoded, width, height, used_dpi, applied, None))
            except Exception as exc:
                results.append((index, None, 0, 0, 0, 0.0, f"{type(exc).__name__}: {exc}"[:200]))
    finally:
        pdf.close()
    return results
