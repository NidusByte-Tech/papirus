"""Verify the digital signatures of a PDF, offline.

Trust model
-----------
A signature is *trusted* when its certificate chain leads to a root in the trust store: the
Mozilla roots shipped with ``certifi`` plus the certificates the user added (``trust_store.py``).
Nothing is downloaded: certificate revocation (CRL/OCSP) is **not** checked unless the PDF itself
embeds revocation data (a DSS dictionary, as PAdES B-LT files do), in which case that data is used.
Intermediate certificates must be embedded in the signature (they normally are).

Per signature the report answers four questions, and ends in one verdict:

* integrity: does the signed byte range still hash to what was signed (and is the CMS signature
  itself valid)?
* coverage: does the signature cover the whole file, or was the file extended afterwards - and if
  so, are the later changes of a kind the signature allows (more signatures, form filling,
  annotations) given its DocMDP level?
* trust: certificate chain to a trusted root (and key usage), expiry, embedded revocation data;
* time: the signing time is only what the signer *claims*, unless a trusted RFC 3161 timestamp
  token is embedded, which is then reported separately.

Verdicts: ``trusted`` (valid and trusted), ``untrusted`` (valid, but the signer is not trusted:
self-signed, unknown issuer, expired ...), ``invalid`` (modified, broken or revoked).
"""

from __future__ import annotations

import io
import logging
from datetime import datetime
from typing import Any

from . import trust_store
from .engine import ENCRYPTED_MESSAGE, INVALID_MESSAGE
from .errors import PdfToolError

MAX_SIGNATURES = 100
NO_SIGNATURES = "Bu PDF'te dijital imza bulunamadı."
LEVELS = {1: "no_changes", 2: "form_filling", 3: "form_filling_and_annotations"}

# pyHanko logs validation failures (an unknown issuer is routine here) with tracebacks; they are
# reported in the result instead, so the library's loggers stay quiet.
for _name in ("pyhanko", "pyhanko_certvalidator"):
    _logger = logging.getLogger(_name)
    _logger.addHandler(logging.NullHandler())
    _logger.propagate = False


def _iso(moment: datetime | None) -> str | None:
    return moment.isoformat() if isinstance(moment, datetime) else None


def _party(name) -> dict[str, str]:
    parts = trust_store.describe_name(name)
    return {"cn": parts["cn"], "o": parts["o"], "name": parts["cn"] or parts["o"] or parts["text"],
            "subject": parts["text"]}


def _problem_reason(status, certificate) -> str | None:
    """Short code for why the chain is not trusted (``None`` when it is)."""
    if status.revoked:
        return "revoked"
    if status.trusted:
        return None
    name = getattr(status.trust_problem_indic, "name", "") or ""
    if certificate.self_signed != "no" and "REVOKED" not in name:
        return "self_signed"  # a certificate that vouches for itself and is not in the store
    if name in {"NO_CERTIFICATE_CHAIN_FOUND", "NO_SIGNING_CERTIFICATE_FOUND"}:
        return "unknown_issuer"
    if "REVOKED" in name:
        return "revoked"
    if name == "EXPIRED" or name.startswith("OUT_OF_BOUNDS"):
        return "expired"
    if name == "NOT_YET_VALID":
        return "not_yet_valid"
    if name == "CHAIN_CONSTRAINTS_FAILURE":
        return "chain_constraints"
    if name.startswith("CRYPTO_CONSTRAINTS"):
        return "weak_algorithm"
    return "not_trusted"


def _certification(embedded) -> tuple[bool, int | None]:
    """``(is_certification_signature, DocMDP level)``."""
    certify = False
    try:
        for reference in embedded.sig_object.get("/Reference") or []:
            if reference.get_object().get("/TransformMethod") == "/DocMDP":
                certify = True
    except (AttributeError, KeyError, TypeError, ValueError):
        pass
    level = None
    try:
        raw = embedded.docmdp_level
        level = int(raw.value) if raw is not None else None
    except (AttributeError, KeyError, TypeError, ValueError):
        pass
    return certify, level


def _coverage(status) -> tuple[str, str]:
    """``(coverage, later_changes)`` codes from the pyHanko status."""
    from pyhanko.sign.validation import SignatureCoverageLevel

    coverage = status.coverage
    if coverage == SignatureCoverageLevel.ENTIRE_FILE:
        return "entire_file", "none"
    if coverage == SignatureCoverageLevel.ENTIRE_REVISION:
        level = status.modification_level
        later = {
            None: "unknown",
            "NONE": "none",
            "LTA_UPDATES": "signature_maintenance",
            "FORM_FILLING": "form_filling",
            "ANNOTATIONS": "annotations",
            "OTHER": "other",
        }.get(getattr(level, "name", None), "other")
        return "revision", later
    if coverage == SignatureCoverageLevel.CONTIGUOUS_BLOCK_FROM_START:
        return "partial", "other"
    return "unclear", "other"


def _timestamp_info(status) -> tuple[str | None, bool | None]:
    stamp = getattr(status, "timestamp_validity", None)
    if stamp is None:
        return None, None
    return _iso(stamp.timestamp), bool(stamp.valid and stamp.intact and stamp.trusted)


def _profile(embedded) -> str:
    sub = str(embedded.sig_object.get("/SubFilter", ""))
    return {"/ETSI.CAdES.detached": "PAdES", "/adbe.pkcs7.detached": "PKCS#7",
            "/ETSI.RFC3161": "RFC 3161"}.get(sub, sub.lstrip("/"))


def _build_item(index: int, embedded, status, *, has_embedded_revocation: bool,
                is_timestamp: bool) -> dict[str, Any]:
    certificate = status.signing_cert
    certify, level = _certification(embedded)
    coverage, later = _coverage(status)
    signing_time = _iso(getattr(status, "signer_reported_dt", None))
    ts_time, ts_trusted = _timestamp_info(status)
    if is_timestamp:
        ts_time, signing_time = _iso(status.timestamp), None
        ts_trusted = bool(status.trusted)
    problem = _problem_reason(status, certificate)
    docmdp_ok = status.docmdp_ok if coverage == "revision" else None

    reasons: list[str] = []  # why the verdict is what it is (hard failures)
    notes: list[str] = []
    if not status.intact:
        reasons.append("document_changed")
    elif not status.valid:
        reasons.append("signature_invalid")
    if coverage in {"partial", "unclear"}:
        reasons.append("coverage_unclear")
    if coverage == "revision":
        if later == "other":
            reasons.append("later_changes")
        elif docmdp_ok is False:
            reasons.append("docmdp_violation")
        elif later in {"form_filling", "signature_maintenance", "annotations"}:
            notes.append(f"later_{later}")
        elif later == "unknown":
            notes.append("later_unchecked")
    if problem == "revoked":
        reasons.append("revoked")
    elif problem:
        notes.append(problem)
    if ts_trusted is False and not is_timestamp:
        notes.append("timestamp_untrusted")
    notes.append("revocation_embedded" if has_embedded_revocation else "revocation_not_checked")

    if reasons:
        verdict = "invalid"
    elif problem or (ts_trusted is False and not is_timestamp):
        verdict = "untrusted"
    else:
        verdict = "trusted"
    validity = certificate["tbs_certificate"]["validity"]
    revocation = "revoked" if status.revoked else (
        "embedded" if has_embedded_revocation else "not_checked_offline")
    return {
        "index": index,
        "field": embedded.field_name,
        "type": "timestamp" if is_timestamp else "signature",
        "kind": "timestamp" if is_timestamp else "certification" if certify else "approval",
        "docmdp_level": LEVELS.get(level) if certify else None,
        "signer": _party(certificate.subject),
        "issuer": _party(certificate.issuer),
        "signing_time": signing_time,
        "timestamp_time": ts_time,
        "timestamp_trusted": ts_trusted,
        "integrity": "valid" if status.intact and status.valid else "invalid",
        "coverage": coverage,
        "later_changes": later,
        "docmdp_ok": docmdp_ok,
        "trusted": bool(status.trusted),
        "trust_problem": problem,
        "revocation": revocation,
        "digest": status.md_algorithm,
        "profile": _profile(embedded),
        "certificate_valid_from": validity["not_before"].native.isoformat(),
        "certificate_valid_to": validity["not_after"].native.isoformat(),
        "verdict": verdict,
        "reasons": reasons,
        "notes": notes,
    }


def _failed_item(index: int, embedded) -> dict[str, Any]:
    """A signature the library could not evaluate at all (damaged or unsupported)."""
    try:
        field = embedded.field_name
    except Exception:
        field = ""
    nobody = {"cn": "", "o": "", "name": "", "subject": ""}
    return {
        "index": index, "field": field, "type": "signature", "kind": "approval",
        "docmdp_level": None, "signer": dict(nobody), "issuer": dict(nobody),
        "signing_time": None, "timestamp_time": None, "timestamp_trusted": None,
        "integrity": "invalid", "coverage": "unclear", "later_changes": "unknown",
        "docmdp_ok": None, "trusted": False, "trust_problem": None,
        "revocation": "not_checked_offline", "digest": "", "profile": "",
        "certificate_valid_from": None, "certificate_valid_to": None,
        "verdict": "invalid", "reasons": ["unreadable_signature"], "notes": [],
    }


def verify_pdf(data: bytes) -> dict[str, Any]:
    """Verify every signature in ``data``; returns the JSON-ready report."""
    from pyhanko.pdf_utils.misc import PdfError
    from pyhanko.pdf_utils.reader import PdfFileReader
    from pyhanko.sign.validation import (
        DocumentSecurityStore,
        validate_pdf_signature,
        validate_pdf_timestamp,
    )
    from pyhanko_certvalidator import ValidationContext

    if not data:
        raise PdfToolError("PDF dosyası boş.")
    try:
        reader = PdfFileReader(io.BytesIO(data), strict=False)
        if reader.encrypted:
            raise PdfToolError(ENCRYPTED_MESSAGE)
        embedded_signatures = list(reader.embedded_signatures)
    except PdfToolError:
        raise
    except (PdfError, ValueError, KeyError, TypeError, OSError, RecursionError) as exc:
        raise PdfToolError(INVALID_MESSAGE) from exc

    roots, mozilla, user = trust_store.all_roots()
    report: dict[str, Any] = {
        "count": len(embedded_signatures),
        "signatures": [],
        "trust": {"mozilla_roots": mozilla, "user_roots": user, "revocation_checked_online": False},
        "truncated": len(embedded_signatures) > MAX_SIGNATURES,
        "message": "" if embedded_signatures else NO_SIGNATURES,
    }
    if not embedded_signatures:
        return report

    context_args = {"trust_roots": roots, "allow_fetching": False, "revocation_mode": "soft-fail"}
    has_embedded = False
    dss = None
    try:
        dss = DocumentSecurityStore.read_dss(reader)
        has_embedded = bool(dss.crls or dss.ocsps)
    except Exception:  # no DSS (or an unreadable one): nothing embedded to use
        dss = None

    def make_context() -> ValidationContext:
        if dss is not None:
            return dss.as_validation_context(context_args)
        return ValidationContext(**context_args)

    for index, embedded in enumerate(embedded_signatures[:MAX_SIGNATURES], start=1):
        try:
            is_timestamp = str(embedded.sig_object_type) == "/DocTimeStamp"
            context = make_context()
            if is_timestamp:
                status = validate_pdf_timestamp(embedded, validation_context=context)
            else:
                status = validate_pdf_signature(embedded, signer_validation_context=context)
            item = _build_item(
                index, embedded, status, has_embedded_revocation=has_embedded,
                is_timestamp=is_timestamp,
            )
        except Exception:  # hostile files must never break the whole report
            item = _failed_item(index, embedded)
        report["signatures"].append(item)
    return report


def overall_verdict(report: dict[str, Any]) -> str:
    verdicts = {item["verdict"] for item in report["signatures"]}
    for verdict in ("invalid", "untrusted", "trusted"):
        if verdict in verdicts:
            return verdict
    return "none"
