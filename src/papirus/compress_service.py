"""PDF compression: image recompression plus structural clean-up.

``compress_pdf(document, level)`` is the original three-preset behaviour. Passing
``CompressOptions`` (the "advanced" view) adds a JPEG quality, a target resolution in DPI,
grayscale images, a lossless-only mode and optional removal of metadata, embedded files and
JavaScript. As soon as any option is given the structural clean-up also runs: identical
streams are merged into one object, page thumbnails and PieceInfo are dropped and Flate
streams are recompressed at level 9. A request with ``level`` alone is byte-for-byte what it
always was.
"""

from __future__ import annotations

import hashlib
import math
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

import pikepdf

from . import engine
from . import spool as spool_module
from .errors import PdfToolError
from .spool import Source

# level -> (JPEG quality, longest side in pixels). Used when no DPI is requested and as the
# fallback for images whose size on the page cannot be determined.
_COMPRESSION_PRESETS = {
    "light": (84, 2400),
    "balanced": (68, 1800),
    "strong": (46, 1280),
}
DPI_CHOICES = {72, 96, 150, 200, 300}
MIN_QUALITY, MAX_QUALITY = 30, 95
_DPI_TOLERANCE = 0.98  # images within 2% of the target are left at their size
_FORM_DEPTH = 6

_FLATE_LOCK = threading.Lock()


@dataclass(frozen=True)
class CompressOptions:
    """Advanced settings; ``None`` means "not given" (the preset decides).

    ``dpi`` is a number from ``DPI_CHOICES``, ``0`` for "original" (never downsample) or
    ``None`` for the preset's longest-side rule.
    """

    quality: int | None = None
    dpi: int | None = None
    grayscale: bool | None = None
    lossless: bool | None = None
    strip_metadata: bool | None = None
    strip_extras: bool | None = None

    @property
    def advanced(self) -> bool:
        return any(value is not None for value in vars(self).values())


def parse_dpi(value: str | int | None) -> int | None:
    if value is None or value == "":
        return None
    if str(value).strip().lower() in {"original", "0"}:
        return 0
    try:
        dpi = int(value)
    except (TypeError, ValueError):
        raise PdfToolError("Geçersiz çözünürlük.") from None
    if dpi not in DPI_CHOICES:
        raise PdfToolError("Geçersiz çözünürlük.")
    return dpi


@contextmanager
def _flate_level(level: int) -> Iterator[None]:
    """The Flate level is a process-wide pikepdf setting: hold a lock while it is changed."""
    with _FLATE_LOCK:
        pikepdf.settings.set_flate_compression_level(level)
        try:
            yield
        finally:
            pikepdf.settings.set_flate_compression_level(-1)


# ───────────── Structure: thumbnails, metadata, extras ─────────────

def _strip_thumbnails(pdf: pikepdf.Pdf) -> None:
    for page in pdf.pages:
        for key in ("/Thumb", "/PieceInfo"):
            if key in page.obj:
                del page.obj[key]
    if "/PieceInfo" in pdf.Root:
        del pdf.Root["/PieceInfo"]


def _strip_metadata(pdf: pikepdf.Pdf) -> None:
    """Remove the document information dictionary and every XMP packet (document and pages)."""
    if "/Info" in pdf.trailer:
        del pdf.trailer["/Info"]
    if "/Metadata" in pdf.Root:
        del pdf.Root["/Metadata"]
    for page in pdf.pages:
        if "/Metadata" in page.obj:
            del page.obj["/Metadata"]


def _is_dictionary(value) -> bool:
    return isinstance(value, pikepdf.Object) and value._type_code == pikepdf.ObjectType.dictionary


def _is_array(value) -> bool:
    return isinstance(value, pikepdf.Object) and value._type_code == pikepdf.ObjectType.array


def _is_javascript(action, depth: int = 0) -> bool:
    if depth > 8 or not _is_dictionary(action):
        return False
    if action.get("/S") == "/JavaScript" or "/JS" in action:
        return True
    following = action.get("/Next")
    if _is_array(following):
        return any(_is_javascript(item, depth + 1) for item in following)
    return _is_javascript(following, depth + 1)


def _strip_javascript_in(container) -> None:
    """Drop JavaScript actions from one dictionary (/A, /OpenAction and /AA entries)."""
    for key in ("/A", "/OpenAction"):
        if key in container and _is_javascript(container[key]):
            del container[key]
    additional = container.get("/AA")
    if _is_dictionary(additional) and any(_is_javascript(additional[key]) for key in additional):
        del container["/AA"]


def _strip_extras(pdf: pikepdf.Pdf) -> None:
    """Remove embedded files (attachments, file-attachment annotations, associated files,
    portfolio collections) and every JavaScript action (document-level scripts, open actions,
    link, form-field and page triggers)."""
    root = pdf.Root
    names = root.get("/Names")
    if _is_dictionary(names):
        for key in ("/EmbeddedFiles", "/JavaScript"):
            if key in names:
                del names[key]
    for key in ("/AF", "/Collection"):
        if key in root:
            del root[key]
    _strip_javascript_in(root)
    for obj in pdf.objects:
        # an indirect number (e.g. an indirect /Length) comes back as a plain Python int
        if not isinstance(obj, pikepdf.Object) or obj._type_code not in (
            pikepdf.ObjectType.dictionary, pikepdf.ObjectType.stream
        ):
            continue
        if "/AF" in obj:
            del obj["/AF"]
        _strip_javascript_in(obj)
    for page in pdf.pages:
        annotations = page.obj.get("/Annots")
        if _is_array(annotations):
            kept = [a for a in annotations if a.get("/Subtype") != "/FileAttachment"]
            if len(kept) != len(annotations):
                page.obj["/Annots"] = pikepdf.Array(kept)


# ───────────── Duplicate stream merging ─────────────

def _unparse(value) -> str:
    """Canonical text of a dictionary value (plain numbers come back as Python values)."""
    if isinstance(value, pikepdf.Object):
        return value.unparse().decode("latin-1")
    return f"{type(value).__name__}:{value}"


def _stream_key(stream: pikepdf.Stream) -> bytes | None:
    """Identity of a stream: its raw bytes plus its dictionary (references compared by number)."""
    try:
        raw = stream.read_raw_bytes()
        entries = sorted(
            f"{key}={_unparse(stream[key])}" for key in stream if key != "/Length"
        )
    except Exception:
        return None
    digest = hashlib.sha256(raw)
    digest.update("\0".join(entries).encode("utf-8", "surrogatepass"))
    return digest.digest()


def _redirect(container, mapping: dict[tuple[int, int], pikepdf.Object]) -> None:
    """Point every reference to a duplicate (in direct children of ``container``) at the
    surviving object."""
    kind = container._type_code
    if kind in (pikepdf.ObjectType.dictionary, pikepdf.ObjectType.stream):
        slots = list(container.keys())
    elif kind == pikepdf.ObjectType.array:
        slots = range(len(container))
    else:
        return
    for slot in slots:
        child = container[slot]
        if not isinstance(child, pikepdf.Object):  # plain numbers and booleans
            continue
        if child.is_indirect:
            target = mapping.get(child.objgen)
            if target is not None:
                container[slot] = target
        elif child._type_code in (pikepdf.ObjectType.dictionary, pikepdf.ObjectType.array):
            _redirect(child, mapping)


def merge_duplicate_streams(pdf: pikepdf.Pdf, max_passes: int = 4) -> set[tuple[int, int]]:
    """Merge indirect streams with identical bytes and dictionaries into one object.

    Repeated passes catch chains (two identical images whose identical soft masks were only
    recognised as equal after the masks were merged). Returns the object ids that were
    replaced; they become unreferenced and are not written.
    """
    removed: set[tuple[int, int]] = set()
    for _ in range(max_passes):
        survivors: dict[bytes, pikepdf.Object] = {}
        mapping: dict[tuple[int, int], pikepdf.Object] = {}
        for obj in pdf.objects:
            if not isinstance(obj, pikepdf.Stream) or obj.objgen in removed:
                continue
            if obj.get("/Type") in ("/ObjStm", "/XRef"):
                continue
            key = _stream_key(obj)
            if key is None:
                continue
            kept = survivors.setdefault(key, obj)
            if kept.objgen != obj.objgen:
                mapping[obj.objgen] = kept
        if not mapping:
            break
        _redirect(pdf.trailer, mapping)
        for obj in pdf.objects:
            if obj.objgen != (0, 0) and obj.objgen not in mapping:
                _redirect(obj, mapping)
        removed.update(mapping)
    return removed


# ───────────── Image placement (effective DPI) ─────────────

def _multiply(first: tuple, second: tuple) -> tuple:
    """Matrix product ``first x second`` for PDF [a b c d e f] matrices."""
    a1, b1, c1, d1, e1, f1 = first
    a2, b2, c2, d2, e2, f2 = second
    return (
        a1 * a2 + b1 * c2, a1 * b2 + b1 * d2,
        c1 * a2 + d1 * c2, c1 * b2 + d1 * d2,
        e1 * a2 + f1 * c2 + e2, e1 * b2 + f1 * d2 + f2,
    )


def _walk_placements(content, resources, matrix: tuple, found: dict, depth: int, seen: set):
    try:
        instructions = pikepdf.parse_content_stream(content)
    except Exception:
        return
    xobjects = resources.get("/XObject") if _is_dictionary(resources) else None
    stack: list[tuple] = []
    for instruction in instructions:
        operator = str(instruction.operator)
        operands = instruction.operands
        if operator == "q":
            stack.append(matrix)
        elif operator == "Q":
            if stack:
                matrix = stack.pop()
        elif operator == "cm" and len(operands) == 6:
            try:
                matrix = _multiply(tuple(float(value) for value in operands), matrix)
            except (TypeError, ValueError):
                continue
        elif operator == "Do" and operands and xobjects is not None:
            name = str(operands[0])
            target = xobjects.get(name)
            if target is None or not isinstance(target, pikepdf.Stream):
                continue
            subtype = target.get("/Subtype")
            if subtype == "/Image":
                width, height = math.hypot(matrix[0], matrix[1]), math.hypot(matrix[2], matrix[3])
                best = found.get(target.objgen, (0.0, 0.0))
                found[target.objgen] = (max(best[0], width), max(best[1], height))
            elif subtype == "/Form" and depth < _FORM_DEPTH and target.objgen not in seen:
                try:
                    form_matrix = tuple(float(v) for v in target.get("/Matrix", (1, 0, 0, 1, 0, 0)))
                except (TypeError, ValueError):
                    form_matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
                inner = target.get("/Resources", resources)
                _walk_placements(
                    target, inner, _multiply(form_matrix, matrix), found, depth + 1,
                    seen | {target.objgen},
                )


def image_placements(pdf: pikepdf.Pdf) -> dict[tuple[int, int], tuple[float, float]]:
    """Largest size (width, height in points) at which every image is painted on a page,
    found by following ``cm`` / ``q`` / ``Q`` and ``Do`` (also inside form XObjects)."""
    found: dict[tuple[int, int], tuple[float, float]] = {}
    identity = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    for page in pdf.pages:
        try:
            resources = page.obj.get("/Resources")
            if resources is None:
                node = page.obj.get("/Parent")
                while node is not None and resources is None:
                    resources = node.get("/Resources")
                    node = node.get("/Parent")
            _walk_placements(page, resources, identity, found, 0, set())
        except Exception:
            continue
    return found


# ───────────── Images ─────────────

def _compressible_images(pdf, exclude: set[tuple[int, int]] = frozenset()) -> list[tuple[int, int]]:
    """Ids of photo-like image XObjects worth recompressing (not masks, not 1-bit scans)."""
    stencils: set[tuple[int, int]] = set()  # soft masks and masks: lossy JPEG would harm them
    images: dict[tuple[int, int], pikepdf.Object] = {}
    for obj in pdf.objects:
        if not isinstance(obj, pikepdf.Stream) or obj.get("/Subtype") != "/Image":
            continue
        images[obj.objgen] = obj
        for key in ("/SMask", "/Mask"):
            mask = obj.get(key)
            if isinstance(mask, pikepdf.Stream):
                stencils.add(mask.objgen)
    return [
        objgen for objgen, obj in sorted(images.items())
        if objgen not in stencils
        and objgen not in exclude
        and not obj.get("/ImageMask", False)
        and "/Mask" not in obj
        and int(obj.get("/BitsPerComponent", 8)) > 1
    ]


def _targets(
    pdf, image_ids: list[tuple[int, int]], dpi: int | None, max_dimension: int
) -> list[tuple[tuple[int, int], int | None, int | None]]:
    """Per image, the pixel box it may be shrunk to."""
    if dpi is None:
        return [(object_id, max_dimension, max_dimension) for object_id in image_ids]
    if dpi == 0:  # keep the original resolution
        return [(object_id, None, None) for object_id in image_ids]
    placements = image_placements(pdf)
    items = []
    for object_id in image_ids:
        placed = placements.get(object_id)
        if not placed or placed[0] <= 0 or placed[1] <= 0:
            items.append((object_id, max_dimension, max_dimension))  # size on page unknown
            continue
        width = max(1, math.ceil(placed[0] / 72 * dpi))
        height = max(1, math.ceil(placed[1] / 72 * dpi))
        image = pdf.get_object(object_id)
        try:
            pixels = (int(image.get("/Width", 0)), int(image.get("/Height", 0)))
        except (TypeError, ValueError):
            pixels = (0, 0)
        if width >= pixels[0] * _DPI_TOLERANCE and height >= pixels[1] * _DPI_TOLERANCE:
            items.append((object_id, None, None))  # already at or below the target
        else:
            items.append((object_id, width, height))
    return items


def _resample(
    pdf, document: Source, quality: int, items: list, grayscale: bool
) -> dict[str, int]:
    """Recompress the images of ``pdf`` (opened from ``document``), in parallel if worthwhile."""
    from . import parallel_tasks, workers

    parallel = workers.should_parallelize(len(items))
    chunks = workers.split_chunks(items, workers.worker_count() if parallel else 1)
    if parallel:
        # Child processes read the document from a file: the spool file itself for large
        # inputs, a short-lived private copy for small ones.
        with spool_module.as_path(document) as path:
            batches = workers.run_chunks(
                parallel_tasks.resample_images, chunks, str(path), quality, grayscale
            )
    else:
        source = document if spool_module.is_memory(document) else str(document)
        batches = workers.run_chunks(
            parallel_tasks.resample_images, chunks, source, quality, grayscale, parallel=False,
        )
    recompressed = downsampled = saved = 0
    for batch in batches:
        for object_id, data, width, height, gray, shrunk, original_size in batch:
            obj = pdf.get_object(object_id)
            obj.write(data, filter=pikepdf.Name.DCTDecode)
            obj.Width, obj.Height, obj.BitsPerComponent = width, height, 8
            obj.ColorSpace = pikepdf.Name.DeviceGray if gray else pikepdf.Name.DeviceRGB
            for stale in ("/Decode", "/DecodeParms"):
                if stale in obj:
                    del obj[stale]
            recompressed += 1
            downsampled += int(shrunk)
            saved += original_size - len(data)
    return {
        "recompressed": recompressed,
        "downsampled": downsampled,
        "skipped": len(items) - recompressed,
        "saved_bytes": saved,
    }


# ───────────── Entry points ─────────────

def compress_pdf_report(
    document: Source,
    level: str = "balanced",
    options: CompressOptions | None = None,
    *,
    spool: bool = False,
):
    """Compress ``document``. Returns ``(result, report)``.

    The result is never larger than the input: if nothing helped, the original is returned
    (a copy when ``spool``) and ``report["unchanged"]`` is true. ``report`` has ``images``
    (recompressed / downsampled / skipped counts and ``saved_bytes``), ``structure_saved_bytes``,
    ``merged_streams``, ``lossless`` and ``advanced``.
    """
    with engine.open_pdf(document):
        pass  # rejects empty, unreadable and encrypted files with the friendly message
    if level not in _COMPRESSION_PRESETS:
        raise PdfToolError("Geçersiz sıkıştırma seviyesi seçildi.")
    options = options or CompressOptions()
    if options.quality is not None and not MIN_QUALITY <= options.quality <= MAX_QUALITY:
        raise PdfToolError("Geçersiz JPEG kalitesi.")
    if options.dpi not in (None, 0) and options.dpi not in DPI_CHOICES:
        raise PdfToolError("Geçersiz çözünürlük.")

    preset_quality, max_dimension = _COMPRESSION_PRESETS[level]
    quality = options.quality if options.quality is not None else preset_quality
    advanced = options.advanced
    lossless = bool(options.lossless)
    images = {"recompressed": 0, "downsampled": 0, "skipped": 0, "saved_bytes": 0}
    merged = 0
    try:
        with engine.open_pdf(document) as pdf:
            removed: set[tuple[int, int]] = set()
            if advanced:
                if options.strip_extras:
                    _strip_extras(pdf)
                if options.strip_metadata:
                    _strip_metadata(pdf)
                _strip_thumbnails(pdf)
                removed = merge_duplicate_streams(pdf)
                merged = len(removed)
            if not lossless:
                image_ids = _compressible_images(pdf, removed)
                items = _targets(pdf, image_ids, options.dpi, max_dimension)
                images = _resample(pdf, document, quality, items, bool(options.grayscale))
            if advanced:
                with _flate_level(9):
                    compressed = engine.save_pdf(pdf, recompress_flate=True, spool=spool)
            else:
                compressed = engine.save_pdf(pdf, recompress_flate=True, spool=spool)
    except Exception as exc:
        raise PdfToolError("PDF güvenli biçimde sıkıştırılamadı.") from exc

    original_size = spool_module.source_size(document)
    compressed_size = compressed.size if spool else len(compressed)
    report = {
        "images": images,
        "merged_streams": merged,
        "lossless": lossless,
        "advanced": advanced,
        "unchanged": False,
    }
    if compressed_size < original_size:
        report["structure_saved_bytes"] = max(
            0, original_size - compressed_size - images["saved_bytes"]
        )
        return compressed, report
    report["unchanged"] = True
    report["structure_saved_bytes"] = 0
    report["images"] = {"recompressed": 0, "downsampled": 0, "skipped": images["skipped"],
                        "saved_bytes": 0}
    if spool:
        compressed.close()
        return spool_module.copy_source(document), report
    return document, report


def compress_pdf(
    document: Source,
    level: str = "balanced",
    options: CompressOptions | None = None,
    *,
    spool: bool = False,
):
    """Recompress oversized images (multi-core for big files) and repack the file
    with object streams, without removing pages."""
    return compress_pdf_report(document, level, options, spool=spool)[0]
