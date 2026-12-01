from __future__ import annotations

from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

from pypdf import PdfReader, PdfWriter
from pypdf.errors import PdfReadError

from . import engine
from .engine import ENCRYPTED_MESSAGE
from .errors import PdfToolError
from .ranges import parse_page_range, parse_split_groups

__all__ = ["ENCRYPTED_MESSAGE"]


def ensure_not_encrypted(data: bytes) -> None:
    """Raise the friendly "password protected" error if ``data`` is an encrypted PDF."""
    try:
        engine.open_pdf(data, require_pages=False).close()
    except PdfToolError as exc:
        if str(exc) == ENCRYPTED_MESSAGE:
            raise


def _reader(data: bytes) -> PdfReader:
    """pypdf reader, for the code paths that still need pypdf (stamps, OCR, resampling)."""
    if not data:
        raise PdfToolError("PDF dosyası boş.")
    try:
        reader = PdfReader(BytesIO(data))
        if reader.is_encrypted:
            raise PdfToolError(ENCRYPTED_MESSAGE)
        if not reader.pages:
            raise PdfToolError("PDF dosyasında sayfa bulunamadı.")
        return reader
    except PdfToolError:
        raise
    except (PdfReadError, OSError, ValueError) as exc:
        raise PdfToolError("Dosya geçerli veya okunabilir bir PDF değil.") from exc


def _write(writer: PdfWriter) -> bytes:
    """Serialise a pypdf writer, then let the engine repack it compactly."""
    output = BytesIO()
    writer.write(output)
    return engine.optimize(output.getvalue())


def merge_pdfs(documents: list[bytes]) -> bytes:
    if len(documents) < 2:
        raise PdfToolError("Birleştirmek için en az iki PDF seçin.")
    sources = [engine.open_pdf(document) for document in documents]
    try:
        merged = engine.Assembler()
        for source in sources:
            merged.add(source, list(range(len(source.pages))))
        return merged.save()
    finally:
        for source in sources:
            source.close()


def organize_pdf(document: bytes, page_order: str) -> bytes:
    """Keep, remove, duplicate, or reorder pages using a range expression."""
    with engine.open_pdf(document) as source:
        indexes = parse_page_range(page_order, len(source.pages))
        if not indexes:
            raise PdfToolError("Çıktıda en az bir sayfa olmalı.")
        result = engine.Assembler()
        result.add(source, indexes)
        return result.save()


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


def compose_pdfs(documents: list[bytes], composition: str) -> bytes:
    """Compose pages from multiple PDFs using ``1:1-3; 2:all; 1:4@90`` syntax.

    ``@90`` / ``@180`` / ``@270`` rotates the pages of that part clockwise.
    """
    if not documents:
        raise PdfToolError("En az bir PDF seçin.")
    sources = [engine.open_pdf(document) for document in documents]
    try:
        return _compose(sources, composition)
    finally:
        for source in sources:
            source.close()


def _compose(sources: list, composition: str) -> bytes:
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
    return result.save()


def split_pdf(document: bytes, groups_expression: str, stem: str = "") -> bytes:
    with engine.open_pdf(document) as source:
        groups = parse_split_groups(groups_expression, len(source.pages))
        prefix = f"{stem}-" if stem else ""
        digits = max(2, len(str(len(groups))))
        archive = BytesIO()
        with ZipFile(archive, "w", compression=ZIP_DEFLATED) as zip_file:
            for group_number, indexes in enumerate(groups, start=1):
                part = engine.Assembler()
                part.add(source, indexes)
                zip_file.writestr(f"{prefix}bolum-{group_number:0{digits}d}.pdf", part.save())
        return archive.getvalue()


def page_count(document: bytes) -> int:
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


def _resample(pdf, document: bytes, quality: int, max_dimension: int) -> None:
    """Recompress the images of ``pdf`` (opened from ``document``), in parallel if worthwhile."""
    import os
    import tempfile

    import pikepdf

    from . import parallel_tasks, workers

    image_ids = _compressible_images(pdf)
    parallel = workers.should_parallelize(len(image_ids))
    chunks = workers.split_chunks(image_ids, workers.worker_count() if parallel else 1)
    if parallel:
        with tempfile.TemporaryDirectory(prefix="pav-pdf-") as workdir:
            path = os.path.join(workdir, "source.pdf")
            with open(path, "wb") as handle:
                handle.write(document)
            batches = workers.run_chunks(
                parallel_tasks.resample_images, chunks, path, quality, max_dimension
            )
    else:
        batches = workers.run_chunks(
            parallel_tasks.resample_images, chunks, document, quality, max_dimension,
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


def compress_pdf(document: bytes, level: str = "balanced") -> bytes:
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
            compressed = engine.save_pdf(pdf, recompress_flate=True)
    except Exception as exc:
        raise PdfToolError("PDF güvenli biçimde sıkıştırılamadı.") from exc

    return compressed if len(compressed) < len(document) else document
