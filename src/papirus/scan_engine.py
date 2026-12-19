"""Image algorithms of the "Clean up scan" tool: blank detection, skew estimation, enhancement.

Pure NumPy + Pillow (no OpenCV, no SciPy) and no PDF knowledge, so every function can be tested
on synthetic images and runs unchanged in worker processes.

* ``blank_ink_ratio``  - share of "ink" pixels on a low-resolution render, margins and isolated
  specks ignored.
* ``estimate_skew``    - coarse-to-fine projection-profile search on a binarised, downsampled
  page; returns the tilt of the content in degrees.
* ``enhance_image``    - background whitening, auto-levels, despeckle, optional sharpening and
  Color / Grayscale / Black & white output.
* ``encode_image``     - JPEG, CCITT Group 4 (raw strip, ready for /CCITTFaxDecode) or 1-bit
  Flate data for embedding.
"""

from __future__ import annotations

import io
import zlib
from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageFilter

# ───────────── Blank pages ─────────────

BLANK_MARGIN = 0.05  # share of each side ignored (scanner shadows, punch holes, page numbers)
INK_LEVEL = 0.78  # a pixel is ink when darker than this share of the paper level
SPECK_WINDOW = 5  # an ink pixel needs this many ink pixels in its window to count ...
SPECK_NEIGHBOURS = 6  # ... (itself included): smaller dust and noise clusters are ignored
# Share of the page area (inside the margins) that may be ink on a page still called blank.
BLANK_SENSITIVITY = {"low": 0.00005, "medium": 0.0002, "high": 0.0008}


def _box_sum(mask: np.ndarray, size: int) -> np.ndarray:
    """Sum of ``mask`` over a ``size`` x ``size`` window around every pixel (zero padded)."""
    pad = size // 2
    padded = np.pad(mask.astype(np.int32), pad)
    total = np.zeros((padded.shape[0] + 1, padded.shape[1] + 1), dtype=np.int32)
    total[1:, 1:] = padded.cumsum(axis=0).cumsum(axis=1)
    height, width = mask.shape
    return (
        total[size:size + height, size:size + width]
        - total[:height, size:size + width]
        - total[size:size + height, :width]
        + total[:height, :width]
    )


def blank_ink_ratio(gray: np.ndarray) -> float:
    """Share (0..1) of a low-resolution grayscale page (uint8) covered by real ink.

    The paper level is the median grey (so tinted paper and dim scans work); only pixels clearly
    darker than it count, after dropping a margin band and clusters of a few pixels.
    A page whose median is dark (black scan) counts as fully inked.
    """
    height, width = gray.shape
    margin_y, margin_x = max(2, int(height * BLANK_MARGIN)), max(2, int(width * BLANK_MARGIN))
    inner = gray[margin_y:height - margin_y, margin_x:width - margin_x]
    if inner.size == 0:
        return 0.0
    paper = float(np.median(inner))
    if paper < 110:
        return 1.0
    ink = inner < paper * INK_LEVEL
    if not ink.any():
        return 0.0
    if ink.sum() > ink.size * 0.2:  # not a specks question any more
        return float(ink.mean())
    kept = ink & (_box_sum(ink, SPECK_WINDOW) >= SPECK_NEIGHBOURS)
    return float(kept.sum()) / inner.size


# ───────────── Skew ─────────────

SKEW_MAX = 10.0
SKEW_MIN_INK = 0.002  # fraction of ink pixels needed for a meaningful estimate
SKEW_MIN_CONFIDENCE = 1.25  # best score / mean score of the coarse sweep


def _ink_image(gray: np.ndarray, long_side: int) -> Image.Image | None:
    """Downsampled binary ink image (255 = ink), or None when the page has too little content."""
    image = Image.fromarray(gray)
    scale = long_side / max(image.size)
    if scale < 1:
        image = image.resize(
            (max(1, round(image.width * scale)), max(1, round(image.height * scale))),
            Image.Resampling.BOX,
        )
    array = np.asarray(image)
    paper = float(np.median(array))
    if paper < 110:
        return None
    ink = array < paper * 0.72
    if ink.mean() < SKEW_MIN_INK or ink.mean() > 0.5:
        return None
    return Image.fromarray((ink * 255).astype(np.uint8))


def _profile_score(ink: Image.Image, angle: float) -> float:
    """Sharpness of the row projection after turning the page by ``angle`` (counter-clockwise)."""
    rotated = ink.rotate(angle, resample=Image.Resampling.BILINEAR) if angle else ink
    rows = np.asarray(rotated, dtype=np.float32).sum(axis=1)
    return float(rows.var())


def estimate_skew(gray: np.ndarray, max_angle: float = SKEW_MAX) -> tuple[float, float] | None:
    """Tilt of the content in degrees (positive = counter-clockwise) and a confidence value,
    or None when there is nothing reliable to measure.

    The page is binarised and shrunk, then rotated through candidate angles; the angle whose
    row projection is the sharpest (text lines line up) wins. Coarse 1 degree steps, then 0.25
    and finally 0.1 degree around the best one.
    """
    ink = _ink_image(gray, 900)
    if ink is None:
        return None
    coarse_angles = np.arange(-max_angle, max_angle + 0.001, 1.0)
    # Coarse sweep on a smaller copy: speed, and it smooths out single letters.
    small = ink.resize(
        (max(1, ink.width // 2), max(1, ink.height // 2)), Image.Resampling.BOX
    )
    coarse = [_profile_score(small, float(angle)) for angle in coarse_angles]
    mean = float(np.mean(coarse))
    if mean <= 0:
        return None
    best_index = int(np.argmax(coarse))
    confidence = coarse[best_index] / mean
    if best_index in (0, len(coarse) - 1) or confidence < SKEW_MIN_CONFIDENCE:
        return None
    best = float(coarse_angles[best_index])
    for step, span in ((0.25, 1.0), (0.1, 0.3)):
        candidates = np.arange(best - span, best + span + 0.0001, step)
        scores = [_profile_score(ink, float(angle)) for angle in candidates]
        best = float(candidates[int(np.argmax(scores))])
    # Rotating the page by ``best`` made the lines horizontal, so the content was tilted by -best.
    return round(-best, 2) + 0.0, round(confidence, 2)


# ───────────── Enhancement ─────────────

MODES = ("color", "gray", "bw")
JPEG_QUALITY = 80


def _levels(image: Image.Image) -> tuple[int, int]:
    """Black and white points (0..255) of the whitened luminance."""
    histogram = image.convert("L").histogram()
    total = sum(histogram)
    if not total:
        return 0, 255
    target, running, low = total * 0.003, 0, 0
    for value, count in enumerate(histogram):
        running += count
        if running >= target:
            low = value
            break
    return min(low, 110), 240


def _background(channel: Image.Image, dpi: int, floor: float) -> Image.Image:
    """Smooth estimate of the paper brightness: shrink (strokes blur away), take the local
    maximum (what is left is paper), smooth, enlarge."""
    block = max(4, round(dpi / 12))
    width, height = channel.size
    small = channel.resize(
        (max(2, width // block), max(2, height // block)), Image.Resampling.BOX
    )
    small = small.filter(ImageFilter.MaxFilter(7)).filter(ImageFilter.BoxBlur(2))
    background = small.resize((width, height), Image.Resampling.BILINEAR)
    if floor:
        background = background.point(lambda value: max(value, floor))
    return background


def _whiten(image: Image.Image, dpi: int) -> Image.Image:
    """Divide every channel by its background estimate so the paper becomes white."""
    channels = image.split()
    estimates = [_background(channel, dpi, 0) for channel in channels]
    paper = float(np.percentile(np.asarray(estimates[0].resize((64, 64))), 90)) or 255.0
    floor = int(paper * 0.55)  # dark areas (photos, fills) must not be bleached to white
    out = []
    for channel, estimate in zip(channels, estimates, strict=True):
        source = np.asarray(channel)
        divisor = np.maximum(np.asarray(estimate), floor).astype(np.float32)
        result = np.empty_like(source)
        step = 512
        for top in range(0, source.shape[0], step):  # strips keep the float copies small
            part = source[top:top + step].astype(np.float32) * (255.0 / divisor[top:top + step])
            np.clip(part, 0, 255, out=part)
            result[top:top + step] = part.astype(np.uint8)
        out.append(Image.fromarray(result))
    return Image.merge(image.mode, out) if len(out) > 1 else out[0]


def _apply_levels(image: Image.Image, low: int, high: int) -> Image.Image:
    if high <= low:
        return image
    scale = 255.0 / (high - low)
    table = [min(255, max(0, round((value - low) * scale))) for value in range(256)]
    return image.point(table * len(image.getbands()))


def enhance_image(
    image: Image.Image,
    mode: str = "gray",
    dpi: int = 200,
    *,
    despeckle: bool = True,
    sharpen: bool = False,
) -> Image.Image:
    """Clean up a scan: whiten the paper, stretch the levels, remove specks, convert.

    ``mode`` is ``color`` (RGB), ``gray`` (L) or ``bw`` (1-bit, adaptive threshold).
    """
    if mode not in MODES:
        raise ValueError(mode)
    work = image.convert("RGB" if mode == "color" else "L")
    work = _whiten(work, dpi)
    low, high = _levels(work)
    work = _apply_levels(work, low, high)
    if despeckle:
        work = work.filter(ImageFilter.MedianFilter(3))
    if sharpen:
        work = work.filter(ImageFilter.UnsharpMask(radius=1.0, percent=80, threshold=3))
    if mode != "bw":
        return work
    return _binarise(work, dpi)


def _binarise(gray: Image.Image, dpi: int) -> Image.Image:
    """Adaptive threshold: black where a pixel is clearly darker than its neighbourhood mean
    (a box filter) or simply very dark, so solid black areas stay black."""
    radius = max(8, round(dpi / 6))
    mean = np.asarray(gray.filter(ImageFilter.BoxBlur(radius)), dtype=np.float32)
    pixels = np.asarray(gray, dtype=np.float32)
    black = (pixels < mean * 0.7) | (pixels < 90)
    packed = np.where(black, 0, 255).astype(np.uint8)
    return Image.fromarray(packed).convert("1", dither=Image.Dither.NONE)


# ───────────── Encoding ─────────────

@dataclass(frozen=True)
class Encoded:
    """Image data ready to become a PDF image XObject."""

    pdf_filter: str  # "DCTDecode" | "CCITTFaxDecode" | "FlateDecode"
    data: bytes
    width: int
    height: int
    color_space: str  # "DeviceRGB" | "DeviceGray"
    bits: int  # bits per component
    parms: dict | None = None  # /DecodeParms entries


def _g4_strip(image: Image.Image) -> bytes | None:
    """Raw CCITT Group 4 data of a 1-bit image (the strip of a Pillow-written TIFF), or None
    when this Pillow has no libtiff."""
    try:
        buffer = io.BytesIO()
        # One strip: strips of a G4 image are coded independently and could not be concatenated.
        image.save(buffer, format="TIFF", compression="group4", tiffinfo={278: image.height})
        buffer.seek(0)
        tiff = Image.open(buffer)
        tags = tiff.tag_v2
        offsets, counts = tags.get(273), tags.get(279)
        if not offsets or len(offsets) != 1 or tags.get(259) != 4 or tags.get(266, 1) != 1:
            return None
        raw = buffer.getvalue()
        return raw[offsets[0]:offsets[0] + counts[0]]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def encode_image(image: Image.Image, quality: int = JPEG_QUALITY) -> Encoded:
    """JPEG for colour and grey images; CCITT G4 (or 1-bit Flate) for black & white."""
    width, height = image.size
    if image.mode == "1":
        strip = _g4_strip(image)
        if strip:
            # Pillow's TIFF codes black pixels as the "1" runs of CCITT, hence /BlackIs1 true.
            parms = {"K": -1, "Columns": width, "Rows": height, "BlackIs1": True}
            return Encoded("CCITTFaxDecode", strip, width, height, "DeviceGray", 1, parms)
        packed = image.convert("L").point(lambda v: 255 if v > 127 else 0).convert("1")
        return Encoded("FlateDecode", zlib.compress(packed.tobytes(), 9), width, height,
                       "DeviceGray", 1)
    buffer = io.BytesIO()
    if image.mode not in ("RGB", "L"):
        image = image.convert("RGB")
    image.save(buffer, format="JPEG", quality=quality, optimize=True)
    space = "DeviceGray" if image.mode == "L" else "DeviceRGB"
    return Encoded("DCTDecode", buffer.getvalue(), width, height, space, 8)
