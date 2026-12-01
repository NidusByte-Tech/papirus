from __future__ import annotations

import contextlib
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

from PIL import Image
from pypdf import PdfReader, PdfWriter
from pypdf.errors import PdfReadError

from .errors import PdfToolError
from .ranges import parse_page_range, parse_split_groups

ENCRYPTED_MESSAGE = "Bu PDF parola korumalı. Önce parolayı kaldırın."


def ensure_not_encrypted(data: bytes) -> None:
    """Raise the friendly "password protected" error if ``data`` is an encrypted PDF."""
    try:
        encrypted = PdfReader(BytesIO(data)).is_encrypted
    except Exception:
        return
    if encrypted:
        raise PdfToolError(ENCRYPTED_MESSAGE)


def _reader(data: bytes) -> PdfReader:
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
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def merge_pdfs(documents: list[bytes]) -> bytes:
    if len(documents) < 2:
        raise PdfToolError("Birleştirmek için en az iki PDF seçin.")
    writer = PdfWriter()
    for document in documents:
        reader = _reader(document)
        for page in reader.pages:
            writer.add_page(page)
    return _write(writer)


def organize_pdf(document: bytes, page_order: str) -> bytes:
    """Keep, remove, duplicate, or reorder pages using a range expression."""
    reader = _reader(document)
    indexes = parse_page_range(page_order, len(reader.pages))
    if not indexes:
        raise PdfToolError("Çıktıda en az bir sayfa olmalı.")
    writer = PdfWriter()
    for index in indexes:
        writer.add_page(reader.pages[index])
    return _write(writer)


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
    readers = [_reader(document) for document in documents]
    parts = [part.strip() for part in composition.split(";") if part.strip()]
    if not parts:
        raise PdfToolError("Yeni sayfa sırasını yazın.")

    writer = PdfWriter()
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
        if source_index < 0 or source_index >= len(readers):
            raise PdfToolError(
                f"{source_index + 1}. dosya seçili değil. Toplam {len(readers)} dosya var."
            )
        reader = readers[source_index]
        page_expression, rotation = _split_rotation(page_expression)
        for page_index in parse_page_range(page_expression, len(reader.pages)):
            added = writer.add_page(reader.pages[page_index])
            if rotation:
                added.rotate(rotation)
    if not writer.pages:
        raise PdfToolError("Çıktıda en az bir sayfa olmalı.")
    return _write(writer)


def split_pdf(document: bytes, groups_expression: str, stem: str = "") -> bytes:
    reader = _reader(document)
    groups = parse_split_groups(groups_expression, len(reader.pages))
    prefix = f"{stem}-" if stem else ""
    digits = max(2, len(str(len(groups))))
    archive = BytesIO()
    with ZipFile(archive, "w", compression=ZIP_DEFLATED) as zip_file:
        for group_number, indexes in enumerate(groups, start=1):
            writer = PdfWriter()
            for index in indexes:
                writer.add_page(reader.pages[index])
            zip_file.writestr(
                f"{prefix}bolum-{group_number:0{digits}d}.pdf", _write(writer)
            )
    return archive.getvalue()


def page_count(document: bytes) -> int:
    return len(_reader(document).pages)


_COMPRESSION_PRESETS = {
    "light": (84, 2400),
    "balanced": (68, 1800),
    "strong": (46, 1280),
}


def compress_pdf(document: bytes, level: str = "balanced") -> bytes:
    """Reduce duplicate objects and recompress oversized images without removing pages."""
    _reader(document)
    if level not in _COMPRESSION_PRESETS:
        raise PdfToolError("Geçersiz sıkıştırma seviyesi seçildi.")

    quality, max_dimension = _COMPRESSION_PRESETS[level]
    try:
        writer = PdfWriter(clone_from=BytesIO(document))
        for page in writer.pages:
            with contextlib.suppress(Exception):
                page.compress_content_streams()
            for image_file in list(page.images):
                try:
                    image = image_file.image.copy()
                    if max(image.size) > max_dimension:
                        image.thumbnail(
                            (max_dimension, max_dimension),
                            Image.Resampling.LANCZOS,
                        )
                    if image.mode not in {"RGB", "L"}:
                        background = Image.new("RGB", image.size, "white")
                        if "A" in image.getbands():
                            background.paste(image, mask=image.getchannel("A"))
                        else:
                            background.paste(image.convert("RGB"))
                        image = background
                    image_file.replace(image, quality=quality)
                except Exception:
                    continue
        writer.compress_identical_objects()
        compressed = _write(writer)
    except Exception as exc:
        raise PdfToolError("PDF güvenli biçimde sıkıştırılamadı.") from exc

    return compressed if len(compressed) < len(document) else document
