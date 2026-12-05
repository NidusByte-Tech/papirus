"""Synthetic scans for the scan-cleanup tests (Pillow + NumPy only, deterministic)."""

from __future__ import annotations

import io

import numpy as np
from PIL import Image, ImageDraw, ImageFont

_TEXT = (
    "Sayin musteri, ekteki belgede yer alan tutarlar gecen ayki faturaya gore guncellenmistir. "
    "The quick brown fox jumps over the lazy dog while the committee reviews the quarterly "
    "report and approves the revised budget for the next fiscal year without any objection. "
    "Odemeler her ayin besinci gunune kadar yapilmalidir; aksi halde gecikme faizi islenir."
)
LOREM = tuple(_TEXT.split())


def _font(size: int):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # old Pillow
        return ImageFont.load_default()


def text_page(width: int = 1240, height: int = 1754, dpi: int = 150, seed: int = 1) -> Image.Image:
    """A page of printed-looking text (grey levels 0/255), upright, 10-11 pt."""
    rng = np.random.default_rng(seed)
    image = Image.new("L", (width, height), 255)
    draw = ImageDraw.Draw(image)
    font = _font(round(10.5 * dpi / 72))
    pitch = round(15.5 * dpi / 72)
    left, right = round(dpi * 0.9), width - round(dpi * 0.9)
    y = round(dpi * 1.0)
    while y < height - round(dpi * 1.0):
        x = left
        line = []
        while True:
            word = LOREM[int(rng.integers(len(LOREM)))]
            w = draw.textlength(word + " ", font=font)
            if x + w > right:
                break
            line.append(word)
            x += w
        draw.text((left, y), " ".join(line), fill=0, font=font)
        y += pitch
    return image


def bars_page(width: int = 1240, height: int = 1754, dpi: int = 150, seed: int = 1) -> Image.Image:
    """Text-like black bars on white: rows of short horizontal blocks."""
    rng = np.random.default_rng(seed)
    image = Image.new("L", (width, height), 255)
    draw = ImageDraw.Draw(image)
    bar_height, pitch = round(dpi * 0.07), round(dpi * 0.2)
    margin = round(dpi * 0.9)
    for y in range(margin, height - margin, pitch):
        x = margin
        while x < width - margin - 40:
            w = int(rng.integers(30, 160))
            w = min(w, width - margin - x)
            draw.rectangle([x, y, x + w, y + bar_height], fill=0)
            x += w + int(rng.integers(12, 30))
    return image


def scanned(
    image: Image.Image,
    *,
    angle: float = 0.0,
    paper: int = 232,
    noise: float = 4.0,
    specks: int = 40,
    seed: int = 7,
    color: bool = False,
) -> Image.Image:
    """Make a page look scanned: grey paper with a shadow, noise, dust, optional tilt."""
    rng = np.random.default_rng(seed)
    ink = np.asarray(image.convert("L"), dtype=np.float32) / 255.0
    height, width = ink.shape
    ys, xs = np.mgrid[0:height, 0:width]
    shade = 1.0 - 0.06 * (xs / width) - 0.04 * (ys / height)  # soft vignette
    gray = (paper * shade * (0.28 + 0.72 * ink))
    gray += rng.normal(0, noise, gray.shape)
    for _ in range(specks):
        x, y = int(rng.integers(width - 3)), int(rng.integers(height - 3))
        gray[y:y + int(rng.integers(1, 3)), x:x + int(rng.integers(1, 3))] = 60
    result = Image.fromarray(np.clip(gray, 0, 255).astype(np.uint8))
    if color:
        tint = np.stack([np.asarray(result, dtype=np.float32) * f for f in (1.0, 0.97, 0.88)], -1)
        result = Image.fromarray(np.clip(tint, 0, 255).astype(np.uint8), "RGB")
    if angle:
        result = result.rotate(angle, resample=Image.Resampling.BICUBIC,
                               fillcolor=(int(paper * 0.9),) * 3 if color else int(paper * 0.9))
    return result


def blank_scan(width: int = 1240, height: int = 1754, seed: int = 3) -> Image.Image:
    """A genuinely empty page with scanner noise, dust and a dark edge shadow."""
    image = scanned(Image.new("L", (width, height), 255), noise=5.0, specks=60, seed=seed)
    array = np.asarray(image).copy()
    array[:, :14] = 90  # scanner edge shadow (inside the ignored margin)
    return Image.fromarray(array)


def marked_scan(width: int = 1240, height: int = 1754, mark: int = 22) -> Image.Image:
    """Nearly blank page with one small mark (a stamp-sized square) in the middle."""
    base = Image.new("L", (width, height), 255)
    ImageDraw.Draw(base).rectangle(
        [width // 2, height // 2, width // 2 + mark, height // 2 + mark], fill=0
    )
    return scanned(base, noise=5.0, specks=60, seed=5)


def pdf_from_images(images: list[Image.Image], dpi: int = 150, quality: int = 85) -> bytes:
    """A PDF with one scanned image per page (JPEG streams, like a real scanner)."""
    buffer = io.BytesIO()
    first, rest = images[0], images[1:]
    first.save(buffer, format="PDF", save_all=True, append_images=rest, resolution=dpi,
               quality=quality)
    return buffer.getvalue()


def vector_text_pdf(pages: int = 1, text: str = "Vector text page") -> bytes:
    from reportlab.pdfgen import canvas

    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=(595, 842))
    for number in range(pages):
        pdf.setFont("Helvetica", 12)
        for line in range(30):
            pdf.drawString(60, 780 - line * 20, f"{text} {number + 1} line {line + 1} lorem ipsum")
        pdf.showPage()
    pdf.save()
    return buffer.getvalue()
