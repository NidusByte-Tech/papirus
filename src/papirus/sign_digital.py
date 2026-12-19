"""Certified digital signatures (PAdES) with pyHanko.

What happens to a file
----------------------
The input is *never* re-saved: pyHanko appends the signature as an incremental update, so the
output starts with exactly the bytes that came in and every signature the file already carries
stays valid (the new revision only adds a signature field/value). Callers must hand the returned
bytes straight to the user and must not process them again.

* Signature type: an *approval* signature (default) or a *certification* signature with a DocMDP
  permission level (no changes / form filling / form filling + annotations). A certification
  signature must be the first signature of a file.
* Profile: PAdES baseline B-B (``ETSI.CAdES.detached``, SHA-256, signing-certificate-v2). Passing
  a ``timestamp_url`` adds an RFC 3161 signature timestamp (B-T): the only network request this
  tool can make, and only when the user entered a URL.
* Visible appearance (optional): a picture (see ``signature_image.py``) with the signer name and
  date, or a plain text box, drawn upright in the box the user placed on a page (the annotation
  appearance carries a /Matrix that undoes the page's /Rotate).

Secrets
-------
The PKCS#12 bytes and the password only exist inside this call: they are never logged, stored,
written to disk or included in an error message. A failure to open the file reports a single
generic message that does not say which of the two was wrong.
"""

from __future__ import annotations

import binascii
import io
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlsplit

from . import engine, sign_visual
from .errors import PdfToolError

MAX_P12_BYTES = 1024 * 1024
MAX_PASSWORD_LENGTH = 256
MAX_TEXT_LENGTH = 200
MAX_URL_LENGTH = 2048
TIMESTAMP_TIMEOUT = 20  # seconds
PERMISSIONS = ("no_changes", "form_filling", "form_filling_and_annotations")

P12_FAILED = "Sertifika dosyası açılamadı: parola yanlış veya dosya geçerli bir .p12/.pfx değil."
P12_MISSING = "Sertifika dosyası (.p12 / .pfx) seçin."
P12_TOO_BIG = "Sertifika dosyası en fazla 1 MB olabilir."
CERT_EXPIRED = "İmza sertifikasının geçerlilik süresi dolmuş."
CERT_NOT_YET_VALID = "İmza sertifikası henüz geçerli değil."
INVALID_PERMISSION = "Geçersiz değişiklik izni seçildi."
INVALID_TSA = "Zaman damgası adresi geçersiz. http:// veya https:// ile başlayan bir adres girin."
TSA_FAILED = "Zaman damgası alınamadı. Adresi ve internet bağlantısını kontrol edin."
CERTIFY_NEEDS_FIRST = "Onay imzası dosyadaki ilk imza olmalıdır; bu PDF'te zaten imza var."
LOCKED_BY_CERTIFICATION = (
    "Bu PDF onay imzasıyla değişikliklere kapatılmış; yeni imza eklenemez."
)
SIGN_FAILED = "PDF imzalanamadı."
APPEARANCE_PAGE = "Görünür imza için tek bir sayfa ve alan seçin."

_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")

LABELS = {
    "tr": {"signed_by": "Dijital olarak imzalayan:", "date": "Tarih:"},
    "en": {"signed_by": "Digitally signed by:", "date": "Date:"},
}


@dataclass
class DigitalSignOptions:
    reason: str = ""
    location: str = ""
    contact: str = ""
    certify: bool = False
    permission: str = "form_filling"
    timestamp_url: str = ""
    language: str = "tr"


# ───────────── Input checks ─────────────

def _clean(text: str, limit: int = MAX_TEXT_LENGTH) -> str | None:
    value = _CONTROL.sub(" ", text or "").strip()[:limit]
    return value or None


def check_timestamp_url(url: str) -> str:
    """The URL of a time-stamp authority; only plain http(s) addresses without credentials."""
    value = (url or "").strip()
    if not value:
        return ""
    if len(value) > MAX_URL_LENGTH or _CONTROL.search(value):
        raise PdfToolError(INVALID_TSA)
    try:
        parts = urlsplit(value)
        host = parts.hostname
        parts.port  # noqa: B018 - raises ValueError for a malformed port
    except ValueError as exc:
        raise PdfToolError(INVALID_TSA) from exc
    if parts.scheme not in {"http", "https"} or not host or parts.username or parts.password:
        raise PdfToolError(INVALID_TSA)
    return value


def _permission(name: str):
    from pyhanko.sign.fields import MDPPerm

    return {
        "no_changes": MDPPerm.NO_CHANGES,
        "form_filling": MDPPerm.FILL_FORMS,
        "form_filling_and_annotations": MDPPerm.ANNOTATE,
    }[name]


def _load_signer(p12: bytes, password: str):
    from pyhanko.sign import signers

    if not p12:
        raise PdfToolError(P12_MISSING)
    if len(p12) > MAX_P12_BYTES:
        raise PdfToolError(P12_TOO_BIG)
    if len(password) > MAX_PASSWORD_LENGTH:
        raise PdfToolError(P12_FAILED)
    try:
        signer = signers.SimpleSigner.load_pkcs12_data(
            p12, [], passphrase=password.encode("utf-8") if password else None
        )
    except Exception:  # no detail: it could hint at the password or the file's contents
        raise PdfToolError(P12_FAILED) from None
    if signer is None or getattr(signer, "signing_cert", None) is None:
        raise PdfToolError(P12_FAILED)
    validity = signer.signing_cert["tbs_certificate"]["validity"]
    now = datetime.now(UTC)
    if validity["not_after"].native < now:
        raise PdfToolError(CERT_EXPIRED)
    if validity["not_before"].native > now:
        raise PdfToolError(CERT_NOT_YET_VALID)
    return signer


def signer_display_name(signer) -> str:
    from .trust_store import display_name

    return display_name(signer.signing_cert.subject)


# ───────────── Appearance ─────────────

def _stamp_classes():
    """pyHanko stamp classes that draw our ReportLab overlay (built lazily: pyHanko is large)."""
    from pyhanko.pdf_utils import generic, layout
    from pyhanko.pdf_utils.content import PdfContent
    from pyhanko.pdf_utils.generic import pdf_name
    from pyhanko.pdf_utils.reader import PdfFileReader
    from pyhanko.stamp.static import StaticContentStamp, StaticStampStyle

    class OverlayPage(PdfContent):
        """A one-page PDF (bytes) imported as a form XObject."""

        def __init__(self, data: bytes):
            super().__init__()
            self._data = data

        def render(self) -> bytes:
            writer = self._ensure_writer
            xobject = writer.import_page_as_xobject(PdfFileReader(io.BytesIO(self._data)), 0)
            name = b"/Import" + binascii.hexlify(uuid.uuid4().bytes)
            self.resources.xobject[name.decode("ascii")] = xobject
            x1, y1, x2, y2 = xobject.get_object()["/BBox"]
            self.box = layout.BoxConstraints(width=abs(x1 - x2), height=abs(y1 - y2))
            return name + b" Do"

    class OverlayStamp(StaticContentStamp):
        def __init__(self, writer, style, box):
            self._user_size = (box.width, box.height)
            shown = box
            if style.rotation in (90, 270):  # drawn upright, so width and height swap
                shown = layout.BoxConstraints(width=box.height, height=box.width)
            super().__init__(writer=writer, style=style, box=shown)

        def as_form_xobject(self):
            xobject = super().as_form_xobject()
            if self.style.rotation:
                matrix = sign_visual.annotation_matrix(self.style.rotation, *self._user_size)
                xobject[pdf_name("/Matrix")] = generic.ArrayObject(
                    [generic.FloatObject(round(value, 6)) for value in matrix]
                )
            return xobject

    @dataclass(frozen=True)
    class OverlayStyle(StaticStampStyle):
        rotation: int = 0

        def create_stamp(self, writer, box, text_params):
            return OverlayStamp(writer, self, box)

    return OverlayPage, OverlayStyle


def _appearance_style(overlay: bytes, rotation: int):
    from pyhanko.pdf_utils import layout

    overlay_page, style_class = _stamp_classes()
    return style_class(
        background=overlay_page(overlay),
        background_layout=layout.SimpleBoxLayoutRule(
            x_align=layout.AxisAlignment.ALIGN_MID,
            y_align=layout.AxisAlignment.ALIGN_MID,
            margins=layout.Margins.uniform(0),
        ),
        background_opacity=1.0,
        border_width=0,
        rotation=rotation,
    )


def _caption(signer_name: str, language: str, with_image: bool, show_name: bool,
             show_date: bool) -> list[str]:
    labels = LABELS.get(language, LABELS["en"])
    moment = datetime.now().astimezone()
    date = sign_visual.format_date(moment, language, with_time=True)
    if with_image:
        lines = [signer_name] if show_name else []
        if show_date:
            lines.append(date)
        return lines
    return [labels["signed_by"], signer_name, f"{labels['date']} {date}"]


# ───────────── Signing ─────────────

def sign_pdf(
    data: bytes,
    p12: bytes,
    password: str,
    options: DigitalSignOptions,
    appearance: dict | None = None,
) -> tuple[bytes, dict]:
    """Sign ``data`` incrementally; returns ``(signed bytes, report)``.

    ``appearance`` (optional): ``{"placement": {page, x, y, w, h}, "image": png bytes or None,
    "show_name": bool, "show_date": bool}``; without it the signature is invisible.
    """
    from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
    from pyhanko.sign import fields, signers
    from pyhanko.sign.general import SigningError

    if options.permission not in PERMISSIONS:
        raise PdfToolError(INVALID_PERMISSION)
    tsa_url = check_timestamp_url(options.timestamp_url)

    # Opening it with the engine rejects empty, damaged and encrypted files (the standard
    # messages); the output below is built from the original bytes only.
    with engine.open_pdf(data) as pdf:
        existing = sign_visual.count_signatures(pdf)
        taken = sign_visual.field_names(pdf)
        placed = None
        if appearance is not None:
            rects = sign_visual.parse_placements([appearance["placement"]], len(pdf.pages))
            if len(rects) != 1:
                raise PdfToolError(APPEARANCE_PAGE)
            index, rect = rects[0]
            page = pdf.pages[index]
            rect = sign_visual.fit_to_page(rect, *sign_visual.displayed_page_size(page))
            user_rect, rotation, _box = sign_visual.displayed_to_user_rect(page, rect)
            placed = (index, rect, user_rect, rotation)

    if options.certify and existing:
        raise PdfToolError(CERTIFY_NEEDS_FIRST)

    signer = _load_signer(p12, password)
    name = signer_display_name(signer)
    number = 1
    while f"Signature{number}" in taken:
        number += 1
    field_name = f"Signature{number}"

    field_spec = stamp_style = None
    if placed is not None:
        index, rect, user_rect, rotation = placed
        image = appearance.get("image")
        lines = _caption(name, options.language, image is not None,
                         bool(appearance.get("show_name", True)),
                         bool(appearance.get("show_date", True)))
        overlay = sign_visual.build_overlay(
            rect[2] - rect[0], rect[3] - rect[1], image, lines, border=image is None)
        stamp_style = _appearance_style(overlay, rotation)
        field_spec = fields.SigFieldSpec(
            sig_field_name=field_name, on_page=index, box=tuple(round(v, 3) for v in user_rect)
        )

    metadata = signers.PdfSignatureMetadata(
        field_name=field_name,
        reason=_clean(options.reason),
        location=_clean(options.location),
        contact_info=_clean(options.contact),
        subfilter=fields.SigSeedSubFilter.PADES,
        md_algorithm="sha256",
        certify=bool(options.certify),
        docmdp_permissions=_permission(options.permission),
    )
    timestamper = None
    if tsa_url:
        from pyhanko.sign.timestamps import HTTPTimeStamper

        timestamper = HTTPTimeStamper(tsa_url, timeout=TIMESTAMP_TIMEOUT)

    try:
        writer = IncrementalPdfFileWriter(io.BytesIO(data), strict=False)
        pdf_signer = signers.PdfSigner(
            metadata, signer, timestamper=timestamper, stamp_style=stamp_style,
            new_field_spec=field_spec,
        )
        output = pdf_signer.sign_pdf(writer, output=io.BytesIO())
        result = output.getvalue()
    except SigningError as exc:
        message = str(exc)
        if "forbids all changes" in message:
            raise PdfToolError(LOCKED_BY_CERTIFICATION) from None
        if "first signature" in message:
            raise PdfToolError(CERTIFY_NEEDS_FIRST) from None
        raise PdfToolError(SIGN_FAILED) from None
    except PdfToolError:
        raise
    except Exception as exc:
        if timestamper is not None and _is_network_error(exc):
            raise PdfToolError(TSA_FAILED) from None
        raise PdfToolError(SIGN_FAILED) from None

    if not result.startswith(data):  # an incremental update always extends the original
        raise PdfToolError(SIGN_FAILED)
    return result, {
        "field": field_name,
        "signer": name,
        "certified": bool(options.certify),
        "permission": options.permission if options.certify else None,
        "visible": placed is not None,
        "timestamped": timestamper is not None,
        "existing_signatures": existing,
    }


def _is_network_error(exc: BaseException) -> bool:
    names = {cls.__name__ for cls in type(exc).__mro__}
    return bool(names & {
        "TimestampRequestError", "ClientError", "TimeoutError", "OSError", "ConnectionError",
        "ServerTimeoutError",
    })
