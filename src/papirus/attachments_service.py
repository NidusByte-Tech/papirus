"""Attachments: files embedded in a PDF.

Two places hold them: the ``/Names`` ``/EmbeddedFiles`` name tree (what viewers list as
"attachments") and ``/FileAttachment`` annotations on pages. ``list_attachments`` reads both;
``save_attachments`` adds files (with a description and an optional ``/AFRelationship`` that also
puts the file spec into the catalog's ``/AF`` array, as PDF/A-3 wants), deletes and renames;
``extract_attachments`` returns one file or a ZIP.

Safety: attachments are only ever read as bytes. Nothing is opened or run. Names that come out of
a PDF are sanitised (``safe_filename``) before they reach a ZIP or a download, and types that run
code when opened (.exe, .js, .bat ...) are flagged ``dangerous`` so the UI can warn first.
"""

from __future__ import annotations

import hashlib
import mimetypes
import re
import unicodedata
from datetime import UTC, datetime
from typing import Any
from zipfile import ZIP_DEFLATED, ZipFile

import pikepdf

from . import engine
from . import spool as spool_module
from .edit_guard import guard_signatures
from .errors import PdfToolError
from .spool import Source

MAX_FILES = 50
MAX_FILE_BYTES = 100 * 1024 * 1024  # one file added by the user
MAX_TOTAL_BYTES = 512 * 1024 * 1024  # all files added in one request (they are held in memory)
MAX_EXTRACT_BYTES = 512 * 1024 * 1024  # one attachment read out of a PDF
MAX_NAME = 150
MAX_DESCRIPTION = 500
RELATIONSHIPS = ("Source", "Data", "Alternative", "Supplement", "Unspecified")
DANGEROUS_EXTENSIONS = frozenset({
    "exe", "js", "bat", "cmd", "ps1", "vbs", "scr", "lnk", "hta", "jar", "msi", "com", "dll",
    "vbe", "jse", "wsf", "reg", "pif", "cpl",
})
MIME_OVERRIDES = {
    "csv": "text/csv", "txt": "text/plain", "xml": "application/xml", "json": "application/json",
    "md": "text/markdown", "pdf": "application/pdf", "png": "image/png", "jpg": "image/jpeg",
    "jpeg": "image/jpeg", "zip": "application/zip",
}
RESERVED = frozenset({"con", "prn", "aux", "nul"} | {f"com{i}" for i in range(1, 10)}
                     | {f"lpt{i}" for i in range(1, 10)})

NOT_FOUND = "Ekli dosya bulunamadı: {name}"
TOO_MANY_FILES = f"Tek seferde en fazla {MAX_FILES} dosya eklenebilir."
TOO_BIG_FILE = "{name}: ekli dosya en fazla {limit} MB olabilir."
TOO_BIG_TOTAL = (
    f"Eklenen dosyaların toplamı en fazla {MAX_TOTAL_BYTES // (1024 * 1024)} MB olabilir."
)
INVALID_DATA = "Geçersiz ek bilgileri."
INVALID_RELATIONSHIP = "Geçersiz ek ilişkisi seçildi."
NAME_TAKEN = "Bu ekli dosya adı zaten kullanılıyor: {name}"
NOTHING_TO_DO = "Eklenecek, silinecek veya yeniden adlandırılacak bir şey yok."
NO_ATTACHMENTS = "Bu PDF'te ekli dosya yok."
EXTRACT_TOO_BIG = "Ekli dosya çıkarılamayacak kadar büyük."
UNREADABLE = "Ekli dosya okunamadı: {name}"


def too_big_file(name: str) -> str:
    return TOO_BIG_FILE.format(name=name, limit=MAX_FILE_BYTES // (1024 * 1024))


# ───────────── Names ─────────────

_BAD_CHARS = re.compile(r'[\x00-\x1f\x7f<>:"|?*]')


def safe_filename(name: Any, fallback: str = "attachment") -> str:
    """A file name that is safe to use on any system: no folders (``../../x`` becomes ``x``), no
    control or reserved characters, no Windows device names (``CON`` becomes ``_CON``), no
    trailing dots or spaces, at most ``MAX_NAME`` characters with the extension kept."""
    text = unicodedata.normalize("NFC", str(name or ""))
    text = re.split(r"[\\/]", text)[-1]
    text = _BAD_CHARS.sub("_", text).strip(" .")
    if not text:
        text = fallback
    stem, dot, extension = text.rpartition(".")
    if not dot:
        stem, extension = text, ""
    if not stem:  # ".gitignore" style: no stem, keep the whole thing as the stem
        stem, extension, dot = text.lstrip("."), "", ""
        stem = stem or fallback
    extension = extension[:20]
    stem = stem.rstrip(" .")[: max(1, MAX_NAME - len(extension) - (1 if dot else 0))]
    if stem.split(".")[0].lower() in RESERVED:
        stem = "_" + stem
    return f"{stem}.{extension}" if dot and extension else stem


def is_dangerous(name: str) -> bool:
    extension = name.rpartition(".")[2].lower() if "." in name else ""
    return extension in DANGEROUS_EXTENSIONS


def unique_name(name: str, taken: set[str]) -> str:
    """``a.txt``, ``a-2.txt`` ... (case-insensitive); the chosen name is added to ``taken``."""
    stem, dot, extension = name.rpartition(".")
    if not dot:
        stem, extension = name, ""
    candidate, counter = name, 1
    while candidate.lower() in taken:
        counter += 1
        candidate = f"{stem}-{counter}{dot}{extension}"
    taken.add(candidate.lower())
    return candidate


def _ascii(name: str) -> str:
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9._ -]", "_", plain) or "attachment"


# ───────────── Reading ─────────────

_DATE = re.compile(r"D:(\d{4})(\d{2})?(\d{2})?(\d{2})?(\d{2})?(\d{2})?")


def _pdf_date(value: Any) -> str | None:
    if value is None:
        return None
    try:
        text = str(value)
    except (pikepdf.PdfError, UnicodeError):
        return None
    match = _DATE.match(text)
    if not match:
        return text[:40] or None
    defaults = (0, 1, 1, 0, 0, 0)
    parts = [int(g) if g else d for g, d in zip(match.groups(), defaults, strict=True)]
    try:
        return datetime(*parts).isoformat(timespec="seconds")
    except ValueError:
        return text[:40]


def _text(value: Any) -> str:
    try:
        return str(value) if value is not None else ""
    except (pikepdf.PdfError, UnicodeError):
        return ""


def _mime(stream: Any) -> str:
    raw = _text(stream.get("/Subtype")) if isinstance(stream, pikepdf.Stream) else ""
    return raw.lstrip("/").replace("#2F", "/").replace("#2f", "/")


def _embedded_stream(spec: Any):
    embedded = spec.get("/EF") if isinstance(spec, pikepdf.Dictionary) else None
    if not isinstance(embedded, pikepdf.Dictionary):
        return None
    for key in ("/UF", "/F", "/DOS", "/Mac", "/Unix"):
        stream = embedded.get(key)
        if isinstance(stream, pikepdf.Stream):
            return stream
    return None


def _spec_name(spec: pikepdf.Dictionary, fallback: str) -> str:
    return _text(spec.get("/UF")) or _text(spec.get("/F")) or fallback


def _size_of(stream: pikepdf.Stream) -> int | None:
    params = stream.get("/Params")
    if isinstance(params, pikepdf.Dictionary) and params.get("/Size") is not None:
        try:
            return int(params["/Size"])
        except (TypeError, ValueError):
            pass
    try:
        return int(stream.get("/DL")) if stream.get("/DL") is not None else int(stream["/Length"])
    except (TypeError, ValueError, KeyError, pikepdf.PdfError):
        return None


def _describe(spec: pikepdf.Dictionary, stream: Any, key: str, source: str, page: int | None):
    name = _spec_name(spec, key)
    safe = safe_filename(name)
    params = stream.get("/Params") if stream is not None else None
    params = params if isinstance(params, pikepdf.Dictionary) else {}
    checksum = None
    try:
        raw = params.get("/CheckSum") if params else None
        checksum = bytes(raw).hex() if raw is not None else None
    except (pikepdf.PdfError, TypeError, ValueError):
        pass
    relationship = _text(spec.get("/AFRelationship")).lstrip("/") or None
    return {
        "id": key, "name": name, "safe_name": safe, "source": source, "page": page,
        "description": _text(spec.get("/Desc")),
        "size": _size_of(stream) if stream is not None else None,
        "mime": _mime(stream) if stream is not None else "",
        "created": _pdf_date(params.get("/CreationDate")) if params else None,
        "modified": _pdf_date(params.get("/ModDate")) if params else None,
        "relationship": relationship, "checksum": checksum, "dangerous": is_dangerous(safe),
        "readable": stream is not None,
    }


def _name_tree(pdf: pikepdf.Pdf) -> pikepdf.NameTree | None:
    names = pdf.Root.get("/Names")
    tree = names.get("/EmbeddedFiles") if isinstance(names, pikepdf.Dictionary) else None
    return pikepdf.NameTree(tree) if tree is not None else None


def _embedded_entries(pdf: pikepdf.Pdf) -> list[tuple[str, Any]]:
    tree = _name_tree(pdf)
    if tree is None:
        return []
    try:
        return [(str(key), spec) for key, spec in tree.items()
                if isinstance(spec, pikepdf.Dictionary)]
    except (pikepdf.PdfError, KeyError, ValueError):
        return []


def _annotation_entries(pdf: pikepdf.Pdf) -> list[tuple[str, Any, Any, int, pikepdf.Dictionary]]:
    """``(id, filespec, annotation, page number, page)`` of every FileAttachment annotation."""
    found = []
    for number, page in enumerate(pdf.pages, start=1):
        annots = page.obj.get("/Annots")
        if not isinstance(annots, pikepdf.Array):
            continue
        for position, annot in enumerate(annots):
            try:
                if str(annot.get("/Subtype")) != "/FileAttachment":
                    continue
                spec = annot.get("/FS")
                if isinstance(spec, pikepdf.Dictionary):
                    found.append((f"annot:{number}:{position}", spec, annot, number, page.obj))
            except (pikepdf.PdfError, AttributeError):
                continue
    return found


def pdfa_level(pdf: pikepdf.Pdf) -> str | None:
    """``"3B"`` for a PDF/A-3b file (read from the XMP ``pdfaid`` entries), else ``None``."""
    try:
        metadata = pdf.Root.get("/Metadata")
        if not isinstance(metadata, pikepdf.Stream):
            return None
        xmp = metadata.read_bytes()[:200_000].decode("utf-8", "ignore")
    except (pikepdf.PdfError, ValueError):
        return None
    part = re.search(r"pdfaid:part(?:>|=[\"'])\s*(\d)", xmp)
    if not part:
        return None
    conformance = re.search(r"pdfaid:conformance(?:>|=[\"'])\s*([A-Za-z])", xmp)
    return part.group(1) + (conformance.group(1).upper() if conformance else "")


def read_attachments(pdf: pikepdf.Pdf) -> list[dict[str, Any]]:
    items = []
    for key, spec in _embedded_entries(pdf):
        items.append(_describe(spec, _embedded_stream(spec), key, "embedded", None))
    for key, spec, _annot, number, _page in _annotation_entries(pdf):
        items.append(_describe(spec, _embedded_stream(spec), key, "annotation", number))
    return items


def list_attachments(source: Source) -> dict[str, Any]:
    with engine.open_pdf(source) as pdf:
        from .sign_visual import count_signatures

        items = read_attachments(pdf)
        return {
            "attachments": items, "count": len(items), "pages": len(pdf.pages),
            "pdfa": pdfa_level(pdf), "signatures": count_signatures(pdf),
            "max_files": MAX_FILES, "max_file_mb": MAX_FILE_BYTES // (1024 * 1024),
        }


# ───────────── Writing ─────────────

def _clean_metadata(metadata: Any, count: int) -> list[dict[str, str]]:
    if metadata in (None, ""):
        metadata = []
    if not isinstance(metadata, list) or len(metadata) > count:
        raise PdfToolError(INVALID_DATA)
    cleaned = []
    for index in range(count):
        item = metadata[index] if index < len(metadata) else {}
        if not isinstance(item, dict):
            raise PdfToolError(INVALID_DATA)
        relationship = str(item.get("relationship") or "").strip()
        if relationship and relationship not in RELATIONSHIPS:
            raise PdfToolError(INVALID_RELATIONSHIP)
        cleaned.append({
            "description": str(item.get("description") or "").strip()[:MAX_DESCRIPTION],
            "relationship": relationship, "name": str(item.get("name") or "").strip(),
        })
    return cleaned


def _af_array(pdf: pikepdf.Pdf, create: bool = False):
    array = pdf.Root.get("/AF")
    if isinstance(array, pikepdf.Array):
        return array
    if create:
        pdf.Root.AF = pikepdf.Array()
        return pdf.Root.AF
    return None


def _drop_from_af(pdf: pikepdf.Pdf, spec: pikepdf.Dictionary) -> None:
    array = _af_array(pdf)
    if array is None or not spec.is_indirect:
        return
    for position in reversed(range(len(array))):
        try:
            if array[position].objgen == spec.objgen:
                del array[position]
        except (pikepdf.PdfError, AttributeError):
            continue
    if len(array) == 0:
        del pdf.Root["/AF"]


def _add_file(pdf: pikepdf.Pdf, tree, taken: set[str], name: str, data: bytes, meta: dict) -> str:
    key = unique_name(safe_filename(meta["name"] or name), taken)
    now = datetime.now(UTC).strftime("D:%Y%m%d%H%M%SZ")
    stream = pdf.make_stream(data)
    stream.Type = pikepdf.Name.EmbeddedFile
    extension = key.rpartition(".")[2].lower() if "." in key else ""
    # the Windows registry answers differently for some types (.csv is "ms-excel" there)
    mime = (MIME_OVERRIDES.get(extension) or mimetypes.guess_type(key)[0]
            or "application/octet-stream")
    stream.Subtype = pikepdf.Name("/" + mime.replace("/", "#2F"))
    stream.Params = pikepdf.Dictionary(
        Size=len(data), CreationDate=pikepdf.String(now), ModDate=pikepdf.String(now),
        CheckSum=pikepdf.String(hashlib.md5(data, usedforsecurity=False).digest()),
    )
    spec = pdf.make_indirect(pikepdf.Dictionary(
        Type=pikepdf.Name.Filespec, F=pikepdf.String(_ascii(key)), UF=pikepdf.String(key),
        EF=pikepdf.Dictionary(F=stream, UF=stream),
    ))
    if meta["description"]:
        spec.Desc = pikepdf.String(meta["description"])
    if meta["relationship"]:
        spec.AFRelationship = pikepdf.Name("/" + meta["relationship"])
        _af_array(pdf, create=True).append(spec)
    tree[key] = spec
    return key


def _find(entries: dict[str, Any], wanted: str) -> str:
    if wanted in entries:
        return wanted
    for key in entries:  # a display name is accepted too
        if key.lower() == wanted.lower():
            return key
    raise PdfToolError(NOT_FOUND.format(name=wanted))


def apply_changes(
    pdf: pikepdf.Pdf,
    files: list[tuple[str, bytes]],
    metadata: Any = None,
    delete: list[str] | None = None,
    renames: dict[str, str] | None = None,
) -> dict[str, int]:
    """Delete, rename, then add. Returns ``{"added", "deleted", "renamed"}``."""
    files = list(files)
    delete = list(delete or [])
    renames = dict(renames or {})
    if len(files) > MAX_FILES:
        raise PdfToolError(TOO_MANY_FILES)
    meta = _clean_metadata(metadata, len(files))
    if not files and not delete and not renames:
        raise PdfToolError(NOTHING_TO_DO)

    embedded = dict(_embedded_entries(pdf))
    annotations = {key: (spec, annot, page) for key, spec, annot, _n, page in
                   _annotation_entries(pdf)}
    tree = _name_tree(pdf)
    removed = 0
    for wanted in delete:
        wanted = str(wanted)
        if wanted.startswith("annot:") and wanted in annotations:
            spec, annot, page = annotations.pop(wanted)
            _drop_from_af(pdf, spec)
            kept = [a for a in page.Annots if not _same_object(a, annot)]
            page.Annots = pikepdf.Array(kept)
            removed += 1
            continue
        key = _find(embedded, wanted)
        _drop_from_af(pdf, embedded[key])
        del tree[key]
        del embedded[key]
        removed += 1

    renamed = 0
    for wanted, new_name in renames.items():
        wanted = str(wanted)
        new_name = safe_filename(new_name, fallback="")
        if not new_name:
            raise PdfToolError(INVALID_DATA)
        if wanted.startswith("annot:") and wanted in annotations:
            spec = annotations[wanted][0]
            spec.F, spec.UF = pikepdf.String(_ascii(new_name)), pikepdf.String(new_name)
            renamed += 1
            continue
        key = _find(embedded, wanted)
        if key == new_name:
            continue
        if any(other.lower() == new_name.lower() for other in embedded if other != key):
            raise PdfToolError(NAME_TAKEN.format(name=new_name))
        spec = embedded.pop(key)
        spec.F, spec.UF = pikepdf.String(_ascii(new_name)), pikepdf.String(new_name)
        del tree[key]
        tree[new_name] = spec
        embedded[new_name] = spec
        renamed += 1

    if files:
        if tree is None:
            tree = pikepdf.NameTree.new(pdf)
            names = pdf.Root.get("/Names")
            if not isinstance(names, pikepdf.Dictionary):
                pdf.Root.Names = pikepdf.Dictionary()
            pdf.Root.Names.EmbeddedFiles = tree.obj
        taken = {key.lower() for key in embedded}
        for (name, data), info in zip(files, meta, strict=True):
            _add_file(pdf, tree, taken, name, data, info)
    elif tree is not None and not embedded and removed:
        del pdf.Root.Names["/EmbeddedFiles"]  # nothing left: no empty tree
    return {"added": len(files), "deleted": removed, "renamed": renamed}


def _same_object(a: Any, b: Any) -> bool:
    try:
        return a.objgen == b.objgen if a.is_indirect and b.is_indirect else a == b
    except (pikepdf.PdfError, AttributeError):
        return False


def save_attachments(
    source: Source,
    files: list[tuple[str, bytes]],
    metadata: Any = None,
    delete: list[str] | None = None,
    renames: dict[str, str] | None = None,
    *,
    allow_breaking_signatures: bool = False,
    spool: bool = False,
):
    """Apply the changes and save. Returns ``(pdf bytes or Blob, report)``; the report says what
    changed and whether the file claims PDF/A conformance that attachments may break."""
    with engine.open_pdf(source) as pdf:
        signed = guard_signatures(pdf, allow_breaking_signatures)
        level = pdfa_level(pdf)
        counts = apply_changes(pdf, files, metadata, delete, renames)
        result = engine.save_pdf(pdf, spool=spool)
    report = dict(counts)
    report["signatures"] = signed
    report["pdfa"] = level
    report["pdfa_broken"] = bool(level and level[0] in "12" and counts["added"])
    return result, report


def remove_all(
    source: Source, *, allow_breaking_signatures: bool = False, spool: bool = False
):
    """Delete every embedded file and FileAttachment annotation (and the ``/AF`` list)."""
    with engine.open_pdf(source) as pdf:
        signed = guard_signatures(pdf, allow_breaking_signatures)
        removed = 0
        names = pdf.Root.get("/Names")
        if isinstance(names, pikepdf.Dictionary) and "/EmbeddedFiles" in names:
            removed += len(_embedded_entries(pdf))
            del names["/EmbeddedFiles"]
        for _key, _spec, annot, _number, page in _annotation_entries(pdf):
            page.Annots = pikepdf.Array([a for a in page.Annots if not _same_object(a, annot)])
            removed += 1
        if "/AF" in pdf.Root:
            del pdf.Root["/AF"]
        result = engine.save_pdf(pdf, spool=spool)
    return result, {"deleted": removed, "signatures": signed}


# ───────────── Extracting ─────────────

def _read_data(stream: pikepdf.Stream, name: str) -> bytes:
    size = _size_of(stream)
    if size is not None and size > MAX_EXTRACT_BYTES:
        raise PdfToolError(EXTRACT_TOO_BIG)
    try:
        data = stream.read_bytes()
    except (pikepdf.PdfError, ValueError, RuntimeError) as exc:
        raise PdfToolError(UNREADABLE.format(name=name)) from exc
    if len(data) > MAX_EXTRACT_BYTES:
        raise PdfToolError(EXTRACT_TOO_BIG)
    return data


def extract_attachments(
    source: Source, names: list[str] | None = None, *, spool: bool = False
) -> tuple[Any, str, str]:
    """``(data, file name, kind)``: one attachment as it is (``kind`` ``file``) or a ZIP
    (``zip``) of the ``names`` (ids from the listing) or, with ``names`` ``None``, of all. File
    names inside the ZIP and the single download name are sanitised and made unique."""
    with engine.open_pdf(source) as pdf:
        entries: dict[str, tuple[str, Any]] = {}
        for key, spec in _embedded_entries(pdf):
            entries[key] = (_spec_name(spec, key), _embedded_stream(spec))
        for key, spec, _annot, _n, _page in _annotation_entries(pdf):
            entries[key] = (_spec_name(spec, key), _embedded_stream(spec))
        if names is None:
            chosen = list(entries)
        else:
            chosen = list(dict.fromkeys(_find(entries, str(name)) for name in names))
        if not chosen:
            raise PdfToolError(NO_ATTACHMENTS)
        if len(chosen) == 1:
            display, stream = entries[chosen[0]]
            if stream is None:
                raise PdfToolError(UNREADABLE.format(name=display))
            data = _read_data(stream, display)
            return (
                spool_module.Blob.from_bytes(data) if spool else data,
                safe_filename(display), "file",
            )
        archive = spool_module.make_sink(spool)
        taken: set[str] = set()
        try:
            with ZipFile(archive, "w", compression=ZIP_DEFLATED) as zip_file:
                for key in chosen:
                    display, stream = entries[key]
                    if stream is None:
                        raise PdfToolError(UNREADABLE.format(name=display))
                    zip_file.writestr(unique_name(safe_filename(display), taken),
                                      _read_data(stream, display))
        except BaseException:
            spool_module.discard_sink(archive)
            raise
        return spool_module.finish_sink(archive), "attachments.zip", "zip"
