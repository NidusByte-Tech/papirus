"""Trust anchors for signature verification: Mozilla's root bundle plus the user's own.

The verifier trusts a signature only if its certificate chain ends in one of these roots. The
Mozilla roots come from ``certifi`` (a data file bundled with the app, no network). The user can
add certificates (.cer, .crt, .pem, .der; Settings -> Trusted certificates); each one is stored as
``<sha256>.pem`` in ``<data_dir>/trusted-certificates``. A user-added certificate is a trust
anchor: a certificate added here (CA or the signer's own self-signed one) makes everything chained
to it trusted, so only add certificates you obtained from a source you trust.

Files with private keys are refused and never stored.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
import tempfile
import threading
from functools import lru_cache
from pathlib import Path

from asn1crypto import pem, x509

from .errors import PdfToolError
from .paths import data_dir

DIRECTORY = "trusted-certificates"
MAX_FILE_BYTES = 256 * 1024
MAX_PER_FILE = 50
MAX_USER_CERTIFICATES = 200

NOT_A_CERTIFICATE = "Dosya bir sertifika gibi görünmüyor. .cer, .crt veya .pem seçin."
HAS_PRIVATE_KEY = "Dosyada özel anahtar var; yalnızca sertifika dosyası (.cer, .crt, .pem) ekleyin."
TOO_MANY = "En fazla {n} güvenilen sertifika eklenebilir."
TOO_BIG = "Sertifika dosyası en fazla 256 KB olabilir."
NOT_SAVED = "Sertifika kaydedilemedi."
NOT_FOUND = "Sertifika bulunamadı."

_lock = threading.Lock()
_ID = re.compile(r"[0-9a-f]{64}")


# ───────────── Names ─────────────

def _first(value) -> str:
    if isinstance(value, (list, tuple)):
        return str(value[0]) if value else ""
    return str(value or "")


def describe_name(name: x509.Name) -> dict[str, str]:
    """``{"cn", "o", "text"}`` of a certificate name (common name, organisation, readable form)."""
    try:
        native = name.native
    except (ValueError, TypeError):
        native = {}
    return {
        "cn": _first(native.get("common_name")),
        "o": _first(native.get("organization_name")),
        "text": name.human_friendly,
    }


def display_name(name: x509.Name) -> str:
    parts = describe_name(name)
    return parts["cn"] or parts["o"] or parts["text"]


def fingerprint(certificate: x509.Certificate) -> str:
    return hashlib.sha256(certificate.dump()).hexdigest()


def describe(certificate: x509.Certificate) -> dict[str, object]:
    subject, issuer = describe_name(certificate.subject), describe_name(certificate.issuer)
    validity = certificate["tbs_certificate"]["validity"]
    return {
        "id": fingerprint(certificate),
        "subject": subject["cn"] or subject["o"] or subject["text"],
        "subject_full": subject["text"],
        "issuer": issuer["cn"] or issuer["o"] or issuer["text"],
        "not_before": validity["not_before"].native.isoformat(),
        "not_after": validity["not_after"].native.isoformat(),
        "self_signed": certificate.self_signed != "no",
        "ca": bool(certificate.ca),
    }


# ───────────── Parsing ─────────────

def parse_certificates(data: bytes) -> list[x509.Certificate]:
    """Certificates from a PEM file (one or more) or a single DER file."""
    if not data or len(data) > MAX_FILE_BYTES:
        raise PdfToolError(TOO_BIG if data else NOT_A_CERTIFICATE)
    if b"PRIVATE KEY" in data:
        raise PdfToolError(HAS_PRIVATE_KEY)
    found: list[x509.Certificate] = []
    try:
        if pem.detect(data):
            for kind, _headers, der in pem.unarmor(data, multiple=True):
                if kind in {"CERTIFICATE", "TRUSTED CERTIFICATE", "X509 CERTIFICATE"}:
                    found.append(x509.Certificate.load(der))
        else:
            found.append(x509.Certificate.load(data))
        for certificate in found:
            certificate.native  # noqa: B018 - fully parse now so broken files fail here
    except (ValueError, TypeError, KeyError, OSError) as exc:
        raise PdfToolError(NOT_A_CERTIFICATE) from exc
    if not found:
        raise PdfToolError(NOT_A_CERTIFICATE)
    if len(found) > MAX_PER_FILE:
        raise PdfToolError(TOO_MANY.format(n=MAX_PER_FILE))
    return found


# ───────────── User anchors (files in the data folder) ─────────────

def directory() -> Path:
    return data_dir() / DIRECTORY


def _files() -> list[Path]:
    try:
        return sorted(path for path in directory().glob("*.pem") if _ID.fullmatch(path.stem))
    except OSError:
        return []


def _load(path: Path) -> x509.Certificate | None:
    try:
        _kind, _headers, der = pem.unarmor(path.read_bytes())
        return x509.Certificate.load(der)
    except (OSError, ValueError, TypeError):
        return None


def user_certificates() -> list[x509.Certificate]:
    with _lock:
        loaded = [_load(path) for path in _files()]
    return [certificate for certificate in loaded if certificate is not None]


def list_user() -> list[dict[str, object]]:
    return sorted(
        (describe(certificate) for certificate in user_certificates()),
        key=lambda info: str(info["subject"]).lower(),
    )


def add(data: bytes) -> list[dict[str, object]]:
    """Store the certificates of an uploaded file; returns what was added (already trusted ones
    are skipped silently)."""
    certificates = parse_certificates(data)
    added: list[dict[str, object]] = []
    with _lock:
        folder = directory()
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise PdfToolError(NOT_SAVED) from exc
        existing = {path.stem for path in _files()}
        for certificate in certificates:
            key = fingerprint(certificate)
            if key in existing:
                continue
            if len(existing) >= MAX_USER_CERTIFICATES:
                raise PdfToolError(TOO_MANY.format(n=MAX_USER_CERTIFICATES))
            handle, temp_name = tempfile.mkstemp(prefix="cert-", suffix=".tmp", dir=folder)
            try:
                with os.fdopen(handle, "wb") as stream:
                    stream.write(pem.armor("CERTIFICATE", certificate.dump()))
                os.replace(temp_name, folder / f"{key}.pem")
            except OSError as exc:
                with contextlib.suppress(OSError):
                    os.unlink(temp_name)
                raise PdfToolError(NOT_SAVED) from exc
            existing.add(key)
            added.append(describe(certificate))
    return added


def remove(identifier: str) -> None:
    if not _ID.fullmatch(identifier or ""):
        raise PdfToolError(NOT_FOUND)
    with _lock:
        try:
            (directory() / f"{identifier}.pem").unlink()
        except FileNotFoundError as exc:
            raise PdfToolError(NOT_FOUND) from exc
        except OSError as exc:
            raise PdfToolError(NOT_SAVED) from exc


# ───────────── Roots used by the verifier ─────────────

@lru_cache(maxsize=1)
def mozilla_roots() -> tuple[x509.Certificate, ...]:
    import certifi

    data = Path(certifi.where()).read_bytes()
    roots = []
    for kind, _headers, der in pem.unarmor(data, multiple=True):
        if kind == "CERTIFICATE":
            try:
                roots.append(x509.Certificate.load(der))
            except (ValueError, TypeError):
                continue
    return tuple(roots)


def all_roots() -> tuple[list[x509.Certificate], int, int]:
    """``(roots, mozilla count, user count)``."""
    mozilla = list(mozilla_roots())
    user = user_certificates()
    return mozilla + user, len(mozilla), len(user)
