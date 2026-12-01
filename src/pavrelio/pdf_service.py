from __future__ import annotations

from contextlib import ExitStack
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

from pypdf import PdfReader, PdfWriter
from pypdf.errors import PdfReadError

from . import engine
from . import spool as spool_module
from .engine import ENCRYPTED_MESSAGE
from .errors import PdfToolError
from .ranges import parse_page_range, parse_split_groups
from .spool import Source

__all__ = ["ENCRYPTED_MESSAGE"]


def ensure_not_encrypted(data: Source) -> None:
    """Raise the friendly "password protected" error if ``data`` is an encrypted PDF."""
    try:
        engine.open_pdf(data, require_pages=False).close()
    except PdfToolError as exc:
        if str(exc) == ENCRYPTED_MESSAGE:
            raise


def _reader(data: Source) -> PdfReader:
    """pypdf reader, for the code paths that still need pypdf (stamps, OCR, resampling).

    A file path is read lazily through an open handle (``close_reader`` closes it); pypdf would
    otherwise copy the whole file into memory.
    """
    try:
        if not spool_module.source_size(data):
            raise PdfToolError("PDF dosyası boş.")
    except OSError as exc:
        raise PdfToolError("Dosya geçerli veya okunabilir bir PDF değil.") from exc
    handle = None
    try:
        if spool_module.is_memory(data):
            reader = PdfReader(BytesIO(data))
        else:
            handle = open(data, "rb")  # noqa: SIM115 - closed by close_reader or on error
            reader = PdfReader(handle)
        if reader.is_encrypted:
            raise PdfToolError(ENCRYPTED_MESSAGE)
        if not reader.pages:
            raise PdfToolError("PDF dosyasında sayfa bulunamadı.")
        return reader
    except PdfToolError:
        if handle:
            handle.close()
        raise
    except (PdfReadError, OSError, ValueError) as exc:
        if handle:
            handle.close()
        raise PdfToolError("Dosya geçerli veya okunabilir bir PDF değil.") from exc


def close_reader(reader: PdfReader) -> None:
    stream = getattr(reader, "stream", None)
    if stream is not None and hasattr(stream, "close"):
        stream.close()


def _write(writer: PdfWriter) -> bytes:
    """Serialise a pypdf writer, then let the engine repack it compactly."""
    output = BytesIO()
    writer.write(output)
    return engine.optimize(output.getvalue())


def merge_pdfs(documents: list[Source], *, spool: bool = False):
    if len(documents) < 2:
        raise PdfToolError("Birleştirmek için en az iki PDF seçin.")
    sources = [engine.open_pdf(document) for document in documents]
    try:
        merged = engine.Assembler()
        for source in sources:
            merged.add(source, list(range(len(source.pages))))
        return merged.save(spool=spool)
    finally:
        for source in sources:
            source.close()


def organize_pdf(document: Source, page_order: str, *, spool: bool = False):
    """Keep, remove, duplicate, or reorder pages using a range expression."""
    with engine.open_pdf(document) as source:
        indexes = parse_page_range(page_order, len(source.pages))
        if not indexes:
            raise PdfToolError("Çıktıda en az bir sayfa olmalı.")
        result = engine.Assembler()
        result.add(source, indexes)
        return result.save(spool=spool)


def _split_rotation(expression: str) -> tuple[str, int]:
    """Split ``"3-5@90"`` into the page expression and a clockwise rotation."""
    if "@" not in expression:
        return expression, 0
    pages, angle_text = (value.strip() for value in expression.rsplit("@", 1))
    try:
        angle = int(angle_text) % 360
    except ValueError as exc:
        raise PdfToolError(f"Geçersiz döndürme açısı: {angle_text!r}") from exc
    if angle % 90:
        raise PdfToolError(f"Geçersiz döndürme açısı: {angle_text!r}")
    return pages, angle


def compose_pdfs(documents: list[Source], composition: str, *, spool: bool = False):
    """Compose pages from multiple PDFs using ``1:1-3; 2:all; 1:4@90`` syntax.

    ``@90`` / ``@180`` / ``@270`` rotates the pages of that part clockwise.
    """
    if not documents:
        raise PdfToolError("En az bir PDF seçin.")
    sources = [engine.open_pdf(document) for document in documents]
    try:
        return _compose(sources, composition, spool)
    finally:
        for source in sources:
            source.close()


def _compose(sources: list, composition: str, spool: bool = False):
    parts = [part.strip() for part in composition.split(";") if part.strip()]
    if not parts:
        raise PdfToolError("Yeni sayfa sırasını yazın.")

    result = engine.Assembler()
    for part in parts:
        if ":" not in part:
            raise PdfToolError(
                f"Geçersiz sıra: {part!r}. Dosya numarasını '1:1-3' şeklinde yazın."
            )
        source_text, page_expression = (value.strip() for value in part.split(":", 1))
        try:
            source_index = int(source_text) - 1
        except ValueError as exc:
            raise PdfToolError(f"Geçersiz dosya numarası: {source_text!r}") from exc
        if source_index < 0 or source_index >= len(sources):
            raise PdfToolError(
                f"{source_index + 1}. dosya seçili değil. Toplam {len(sources)} dosya var."
            )
        source = sources[source_index]
        page_expression, rotation = _split_rotation(page_expression)
        indexes = parse_page_range(page_expression, len(source.pages))
        result.add(source, indexes, rotation)
    if not len(result):
        raise PdfToolError("Çıktıda en az bir sayfa olmalı.")
    return result.save(spool=spool)


def split_pdf(document: Source, groups_expression: str, stem: str = "", *, spool: bool = False):
    """ZIP with one PDF per group. Each part is streamed into the archive (never held whole).

    QPDF keeps the page data it copied for as long as the source document is open, so a
    document stored in a file is re-opened for every part: memory then peaks at the largest
    part instead of the sum of all parts.
    """
    on_disk = not spool_module.is_memory(document)
    with engine.open_pdf(document) as source:
        groups = parse_split_groups(groups_expression, len(source.pages))
        if on_disk:
            source.close()
        prefix = f"{stem}-" if stem else ""
        digits = max(2, len(str(len(groups))))
        zip64 = spool_module.source_size(document) >= 1 << 30  # a part may exceed 2 GiB
        archive = spool_module.make_sink(spool)
        try:
            with ZipFile(archive, "w", compression=ZIP_DEFLATED) as zip_file:
                for group_number, indexes in enumerate(groups, start=1):
                    name = f"{prefix}bolum-{group_number:0{digits}d}.pdf"
                    with ExitStack() as stack:
                        part_source = (
                            stack.enter_context(engine.open_pdf(document)) if on_disk else source
                        )
                        part = engine.Assembler()
                        part.add(part_source, indexes)
                        with zip_file.open(name, "w", force_zip64=zip64) as entry:
                            engine.write_pdf(part.pdf, entry)
                        part.pdf.close()
        except BaseException:
            spool_module.discard_sink(archive)
            raise
        return spool_module.finish_sink(archive)


def page_count(document: Source) -> int:
    return engine.page_count(document)


_COMPRESSION_PRESETS = {
    "light": (84, 2400),
    "balanced": (68, 1800),
    "strong": (46, 1280),
}


def _compressible_images(pdf) -> list[tuple[int, int]]:
    """Ids of photo-like image XObjects worth recompressing (not masks, not 1-bit scans)."""
    import pikepdf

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
        and not obj.get("/ImageMask", False)
        and "/Mask" not in obj
        and int(obj.get("/BitsPerComponent", 8)) > 1
    ]


def _resample(pdf, document: Source, quality: int, max_dimension: int) -> None:
    """Recompress the images of ``pdf`` (opened from ``document``), in parallel if worthwhile."""
    import pikepdf

    from . import parallel_tasks, workers

    image_ids = _compressible_images(pdf)
    parallel = workers.should_parallelize(len(image_ids))
    chunks = workers.split_chunks(image_ids, workers.worker_count() if parallel else 1)
    if parallel:
        # Child processes read the document from a file: the spool file itself for large
        # inputs, a short-lived private copy for small ones.
        with spool_module.as_path(document) as path:
            batches = workers.run_chunks(
                parallel_tasks.resample_images, chunks, str(path), quality, max_dimension
            )
    else:
        source = document if spool_module.is_memory(document) else str(document)
        batches = workers.run_chunks(
            parallel_tasks.resample_images, chunks, source, quality, max_dimension,
            parallel=False,
        )
    for batch in batches:
        for object_id, data, width, height, gray in batch:
            obj = pdf.get_object(object_id)
            obj.write(data, filter=pikepdf.Name.DCTDecode)
            obj.Width, obj.Height, obj.BitsPerComponent = width, height, 8
            obj.ColorSpace = pikepdf.Name.DeviceGray if gray else pikepdf.Name.DeviceRGB
            for stale in ("/Decode", "/DecodeParms"):
                if stale in obj:
                    del obj[stale]


def compress_pdf(document: Source, level: str = "balanced", *, spool: bool = False):
    """Recompress oversized images (multi-core for big files) and repack the file
    with object streams, without removing pages."""
    with engine.open_pdf(document):
        pass  # rejects empty, unreadable and encrypted files with the friendly message
    if level not in _COMPRESSION_PRESETS:
        raise PdfToolError("Geçersiz sıkıştırma seviyesi seçildi.")

    quality, max_dimension = _COMPRESSION_PRESETS[level]
    try:
        with engine.open_pdf(document) as pdf:
            _resample(pdf, document, quality, max_dimension)
            compressed = engine.save_pdf(pdf, recompress_flate=True, spool=spool)
    except Exception as exc:
        raise PdfToolError("PDF güvenli biçimde sıkıştırılamadı.") from exc

    compressed_size = compressed.size if spool else len(compressed)
    if compressed_size < spool_module.source_size(document):
        return compressed
    if spool:
        compressed.close()
        return spool_module.copy_source(document)
    return document
