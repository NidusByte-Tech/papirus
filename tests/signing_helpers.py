"""Throw-away PKI for the signature tests: a test CA, a signer certificate and a PKCS#12 file.

Everything is generated in memory with ``cryptography`` (no network, no files on disk).
"""

from __future__ import annotations

import datetime
import io

import pikepdf
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

PASSWORD = "s3cret-P12-pass"  # noqa: S105 - test value


def _name(common: str, org: str = "Pavrelio Test") -> x509.Name:
    return x509.Name([
        x509.NameAttribute(NameOID.COUNTRY_NAME, "TR"),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, org),
        x509.NameAttribute(NameOID.COMMON_NAME, common),
    ])


def _validity(days: int = 365, back: int = 1):
    now = datetime.datetime.now(datetime.UTC)
    return now - datetime.timedelta(days=back), now + datetime.timedelta(days=days)


def make_ca(common: str = "Pavrelio Test Root CA"):
    key = ec.generate_private_key(ec.SECP256R1())
    start, end = _validity(3650, 2)
    subject = _name(common)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject).issuer_name(subject).public_key(key.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(start).not_valid_after(end)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(x509.KeyUsage(
            digital_signature=True, content_commitment=False, key_encipherment=False,
            data_encipherment=False, key_agreement=False, key_cert_sign=True, crl_sign=True,
            encipher_only=False, decipher_only=False), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .sign(key, hashes.SHA256())
    )
    return key, cert


def make_signer(ca=None, common: str = "Ayse Yilmaz", days: int = 365, back: int = 1,
                crl_url: str | None = None):
    """A signing certificate; issued by ``ca`` (key, cert) or self-signed when ``ca`` is None."""
    key = ec.generate_private_key(ec.SECP256R1())
    start, end = _validity(days, back)
    subject = _name(common, "Pavrelio Signer")
    issuer_key, issuer_name, issuer_cert = (
        (ca[0], ca[1].subject, ca[1]) if ca else (key, subject, None)
    )
    builder = (
        x509.CertificateBuilder()
        .subject_name(subject).issuer_name(issuer_name).public_key(key.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(start).not_valid_after(end)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.KeyUsage(
            digital_signature=True, content_commitment=True, key_encipherment=False,
            data_encipherment=False, key_agreement=False, key_cert_sign=False, crl_sign=False,
            encipher_only=False, decipher_only=False), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.EMAIL_PROTECTION]),
                       critical=False)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
    )
    if crl_url:
        builder = builder.add_extension(x509.CRLDistributionPoints([x509.DistributionPoint(
            full_name=[x509.UniformResourceIdentifier(crl_url)], relative_name=None,
            reasons=None, crl_issuer=None)]), critical=False)
    if issuer_cert is not None:
        builder = builder.add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(issuer_cert.public_key()),
            critical=False)
    return key, builder.sign(issuer_key, hashes.SHA256())


def make_p12(key, cert, chain=(), password: str = PASSWORD) -> bytes:
    encryption = (
        serialization.BestAvailableEncryption(password.encode()) if password
        else serialization.NoEncryption()
    )
    return pkcs12.serialize_key_and_certificates(
        b"test", key, cert, list(chain) or None, encryption)


def pem(cert) -> bytes:
    return cert.public_bytes(serialization.Encoding.PEM)


def der(cert) -> bytes:
    return cert.public_bytes(serialization.Encoding.DER)


def make_pdf(pages: int = 1, size=(300, 400), rotate: int = 0, text: str = "Hello") -> bytes:
    """Simple PDF with a line of Helvetica text per page; optional /Rotate on every page."""
    pdf = pikepdf.Pdf.new()
    font = pdf.make_indirect(pikepdf.Dictionary(
        Type=pikepdf.Name.Font, Subtype=pikepdf.Name.Type1, BaseFont=pikepdf.Name.Helvetica))
    for number in range(pages):
        page = pdf.add_blank_page(page_size=size)
        page.Resources = pikepdf.Dictionary(Font=pikepdf.Dictionary(F1=font))
        page.Contents = pdf.make_stream(
            f"BT /F1 14 Tf 20 {size[1] - 40} Td ({text} {number + 1}) Tj ET".encode())
        if rotate:
            page.Rotate = rotate
    buffer = io.BytesIO()
    pdf.save(buffer)
    return buffer.getvalue()
