"""Output formats of PDF → images: PNG, JPG, WebP, TIFF (single or multi-page), BMP and GIF, plus
the colour modes (colour, grey, 1-bit black and white with a threshold).

Kept apart from ``tools_service`` so the worker processes (``parallel_tasks``) can import it
cheaply. PNG and JPG are saved exactly as before (colour mode, JPEG quality 90, ``optimize``).
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from PIL import Image

from .errors import PdfToolError

FORMATS = {
    "png": "PNG", "jpg": "JPEG", "webp": "WEBP", "tiff": "TIFF", "bmp": "BMP", "gif": "GIF",
}
ALIASES = {"jpeg": "jpg", "tif": "tiff"}
MEDIA_TYPES = {
    "png": "image/png", "jpg": "image/jpeg", "webp": "image/webp", "tiff": "image/tiff",
    "bmp": "image/bmp", "gif": "image/gif",
}
COLOR_MODES = {"color", "gray", "bw"}
TIFF_COMPRESSIONS = {"lzw": "tiff_lzw", "deflate": "tiff_adobe_deflate", "jpeg": "jpeg",
                     "none": "raw"}
MIN_QUALITY, MAX_QUALITY = 1, 100
DEFAULT_JPEG_QUALITY = 90
DEFAULT_WEBP_QUALITY = 80

INVALID_FORMAT = "Geçersiz görsel biçimi."
INVALID_COLOR_MODE = "Geçersiz renk modu."
INVALID_QUALITY = "Geçersiz görsel kalitesi."
INVALID_COMPRESSION = "Geçersiz TIFF sıkıştırması."
INVALID_THRESHOLD = "Geçersiz eşik değeri."


@dataclass(frozen=True)
class ImageOptions:
    """Validated settings of one PDF → images run (picklable, sent to the worker processes)."""

    format: str = "png"
    quality: int = 0  # 0 = the format's default
    lossless: bool = False
    compression: str = "lzw"
    multipage: bool = False
    color_mode: str = "color"
    threshold: int = 128

    @property
    def extension(self) -> str:
        return self.format

    @property
    def plain(self) -> bool:
        """PNG/JPG in colour with the default quality: the original code path, bit for bit."""
        return self.format in {"png", "jpg"} and self.color_mode == "color" and not self.quality


def normalize(
    image_format: str = "png",
    *,
    quality: int | None = 0,
    lossless: bool = False,
    compression: str = "lzw",
    multipage: bool = False,
    color_mode: str = "color",
    threshold: int | None = 128,
) -> ImageOptions:
    """Validate the user's choices (raises :class:`PdfToolError` with a translated message)."""
    image_format = ALIASES.get(str(image_format).lower(), str(image_format).lower())
    if image_format not in FORMATS:
        raise PdfToolError(INVALID_FORMAT)
    if color_mode not in COLOR_MODES:
        raise PdfToolError(INVALID_COLOR_MODE)
    quality = int(quality or 0)
    if quality and not MIN_QUALITY <= quality <= MAX_QUALITY:
        raise PdfToolError(INVALID_QUALITY)
    compression = (compression or "lzw").lower()
    if compression not in TIFF_COMPRESSIONS:
        raise PdfToolError(INVALID_COMPRESSION)
    threshold = 128 if threshold is None else int(threshold)
    if not 1 <= threshold <= 255:
        raise PdfToolError(INVALID_THRESHOLD)
    return ImageOptions(
        image_format, quality, bool(lossless), compression,
        bool(multipage) and image_format == "tiff", color_mode, threshold,
    )


def apply_color_mode(image: Image.Image, options: ImageOptions) -> Image.Image:
    """The rendered RGB page in the wanted mode: RGB, ``L`` or ``1`` (pixels at or above the
    threshold become white). Formats that cannot store a mode get the closest one: JPEG has no
    1-bit mode (black/white values in an ``L`` image), GIF colour pages use a 256-colour palette."""
    mode = options.color_mode
    if mode == "color":
        result = image if image.mode == "RGB" else image.convert("RGB")
    else:
        gray = image.convert("L")
        if mode == "gray":
            result = gray
        else:
            threshold = options.threshold
            table = [255 if value >= threshold else 0 for value in range(256)]
            result = gray.point(table, "1")
    if options.format == "jpg" and result.mode == "1":
        result = result.convert("L")
    if options.format == "gif" and result.mode == "RGB":
        result = result.convert("P", palette=Image.Palette.ADAPTIVE, colors=256)
    return result


def save_arguments(options: ImageOptions, mode: str, dpi: int) -> dict:
    """Keyword arguments of ``Image.save`` for a page of ``mode``."""
    arguments: dict = {}
    fmt = options.format
    if fmt == "jpg":
        arguments = {"quality": options.quality or DEFAULT_JPEG_QUALITY, "optimize": True}
    elif fmt == "webp":
        if options.lossless:
            arguments = {"lossless": True, "quality": options.quality or 80, "method": 4}
        else:
            arguments = {"quality": options.quality or DEFAULT_WEBP_QUALITY, "method": 4}
        return arguments  # WebP carries no resolution
    elif fmt == "tiff":
        compression = options.compression
        if mode == "1" and compression != "none":
            arguments["compression"] = "group4"  # CCITT G4: tiny for black and white
        else:
            arguments["compression"] = TIFF_COMPRESSIONS[compression]
            if compression == "jpeg":
                arguments["quality"] = options.quality or DEFAULT_JPEG_QUALITY
    elif fmt == "gif":
        arguments = {"optimize": True}
        return arguments  # GIF carries no resolution
    arguments["dpi"] = (dpi, dpi)
    return arguments


def encode(image: Image.Image, target, options: ImageOptions, dpi: int) -> None:
    """Save a rendered page (``target``: a path or a binary file object)."""
    prepared = apply_color_mode(image, options)
    prepared.save(
        target, format=FORMATS[options.format], **save_arguments(options, prepared.mode, dpi)
    )


def intermediate(image: Image.Image, options: ImageOptions, target, dpi: int) -> None:
    """A lossless page file for the multi-page TIFF writer: colour mode applied, PNG encoded
    (a 1-bit page stays a tiny 1-bit PNG)."""
    prepared = apply_color_mode(image, options)
    prepared.save(target, format="PNG", dpi=(dpi, dpi))


def _append_pages(handle, pages, options: ImageOptions, dpi: int, name: str, on_page) -> int:
    """Append every page to the open TIFF file ``handle``. The writer object lives only in this
    function: it finalises the last page when it goes out of scope, before the caller closes the
    file (Pillow's writer does this again when it is garbage collected, so it must not outlive
    the file)."""
    from PIL import TiffImagePlugin

    count = 0
    wanted = {"color": "RGB", "gray": "L", "bw": "1"}[options.color_mode]
    with TiffImagePlugin.AppendingTiffWriter(handle) as writer:
        for page in pages:
            prepared = page if page.mode == wanted else apply_color_mode(page, options)
            prepared.encoderinfo = save_arguments(options, prepared.mode, dpi)
            prepared.encoderconfig = ()
            TiffImagePlugin._save(prepared, writer, name)  # noqa: SLF001
            writer.newFrame()
            count += 1
            if on_page is not None:
                on_page(prepared)
    return count


def write_multipage_tiff(
    target: str | os.PathLike,
    pages: Iterable[Image.Image],
    options: ImageOptions,
    dpi: int,
    on_page: Callable[[Image.Image], None] | None = None,
) -> int:
    """Write ``pages`` (any iterable, normally a generator) into one multi-page TIFF at
    ``target``, one page at a time: the pages are never gathered in memory. Returns the page
    count. ``Image.save(save_all=True, append_images=...)`` would first turn the iterable into a
    list, so the frames are appended with Pillow's own ``AppendingTiffWriter`` instead."""
    name = os.fspath(target)
    with open(name, "w+b") as handle:
        return _append_pages(handle, pages, options, dpi, name, on_page)