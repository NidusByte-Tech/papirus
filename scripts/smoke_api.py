"""End-to-end smoke test against a running (packaged) Pavrelio.

Used by CI after each platform build, with the frozen app listening on ``--port``:

    uv run python scripts/smoke_api.py --port 8765

It sends real PDFs through the pikepdf engine (merge, add/remove password) and the
multi-core worker pool (compress, PDF -> images), then checks via /api/health that the
work really ran in worker processes. In a frozen app this proves that the bundled
pikepdf/QPDF libraries load and that spawned workers start without relaunching the GUI.
"""

from __future__ import annotations

import argparse
import io
import json
import sys
import time
import urllib.error
import urllib.request
import uuid
import zipfile

import pikepdf
from PIL import Image, ImageDraw

TIMEOUT = 240  # seconds per request; a hanging worker pool must fail, not stall the job


def make_pdf(pages: int, label: str, size: tuple[int, int] = (1400, 1000)) -> bytes:
    """A PDF with one large photo-like JPEG per page (gives compress something to do)."""
    images = []
    for number in range(pages):
        image = Image.radial_gradient("L").resize(size).convert("RGB")
        draw = ImageDraw.Draw(image)
        for step in range(0, size[0], 40):
            draw.line((step, 0, size[0] - step, size[1]), fill=(step % 255, 90, 160), width=6)
        draw.text((40, 40), f"{label} {number + 1}", fill=(255, 255, 255))
        images.append(image)
    buffer = io.BytesIO()
    images[0].save(buffer, "PDF", save_all=True, append_images=images[1:], quality=95)
    return buffer.getvalue()


def request(base: str, path: str, fields=None, files=None) -> bytes:
    """GET (no fields/files) or multipart POST; raises with the server's message on errors."""
    url = base + path
    if fields is None and files is None:
        req = urllib.request.Request(url)
    else:
        boundary = uuid.uuid4().hex
        body = io.BytesIO()
        for name, value in (fields or {}).items():
            body.write(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'
                       f"{value}\r\n".encode())
        for name, filename, data in files or []:
            body.write(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; '
                       f'filename="{filename}"\r\nContent-Type: application/pdf\r\n\r\n'.encode())
            body.write(data + b"\r\n")
        body.write(f"--{boundary}--\r\n".encode())
        req = urllib.request.Request(url, data=body.getvalue(), method="POST", headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}", "X-Lang": "en"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as response:  # noqa: S310 - localhost
            return response.read()
    except urllib.error.HTTPError as error:
        raise SystemExit(f"{path} failed with HTTP {error.code}: {error.read()[:500]!r}") from None


def health(base: str) -> dict:
    return json.loads(request(base, "/api/health"))


def wait_until_ready(base: str, seconds: int = 90) -> dict:
    deadline = time.monotonic() + seconds
    while True:
        try:
            return health(base)
        except (urllib.error.URLError, ConnectionError, OSError):
            if time.monotonic() > deadline:
                raise SystemExit(f"app did not answer on {base} within {seconds}s") from None
            time.sleep(1)


def text_pdf() -> bytes:
    """One page with a secret in Helvetica (no font file needed)."""
    pdf = pikepdf.Pdf.new()
    font = pdf.make_indirect(pikepdf.Dictionary(
        Type=pikepdf.Name.Font, Subtype=pikepdf.Name.Type1, BaseFont=pikepdf.Name.Helvetica))
    page = pdf.add_blank_page(page_size=(300, 200))
    page.Resources = pikepdf.Dictionary(Font=pikepdf.Dictionary(F1=font))
    page.Contents = pdf.make_stream(
        b"BT /F1 12 Tf 20 150 Td (Name: Ahmet Yilmaz) Tj 0 -30 Td (keep this line) Tj ET")
    buffer = io.BytesIO()
    pdf.save(buffer)
    return buffer.getvalue()


def pages_of(data: bytes) -> int:
    with pikepdf.open(io.BytesIO(data)) as pdf:
        return len(pdf.pages)


def throwaway_p12(password: str) -> bytes:
    """A self-signed signing certificate + key in a PKCS#12 file, made here and never kept."""
    import datetime

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.serialization import pkcs12
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Pavrelio Smoke Test")])
    now = datetime.datetime.now(datetime.UTC)
    cert = (
        x509.CertificateBuilder().subject_name(name).issuer_name(name)
        .public_key(key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=2))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.KeyUsage(
            digital_signature=True, content_commitment=True, key_encipherment=False,
            data_encipherment=False, key_agreement=False, key_cert_sign=False, crl_sign=False,
            encipher_only=False, decipher_only=False), critical=True)
        .sign(key, hashes.SHA256())
    )
    return pkcs12.serialize_key_and_certificates(
        b"smoke", key, cert, None, serialization.BestAvailableEncryption(password.encode()))


def step(name: str, started: float) -> None:
    print(f"  ok  {name} ({time.monotonic() - started:.1f}s)", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    base = f"http://127.0.0.1:{args.port}"

    info = wait_until_ready(base)
    print(f"Pavrelio {info['version']} is up; worker pool: {info.get('parallel')}", flush=True)
    if info["parallel"]["workers"] < 2:
        raise SystemExit("smoke test needs at least 2 workers (set PAVRELIO_WORKERS=2)")
    print(f"Rust module: {info.get('native')}", flush=True)
    if not (info.get("native") or {}).get("available"):
        raise SystemExit("the package is missing the Rust module pavrelio_native (#41)")

    first, second = make_pdf(12, "A"), make_pdf(4, "B")

    started = time.monotonic()
    inputs = [("files", "a.pdf", first), ("files", "b.pdf", second)]
    merged = request(base, "/api/merge", files=inputs)
    assert pages_of(merged) == 16, "merge lost pages"
    step("merge (pikepdf engine)", started)

    started = time.monotonic()
    protect = {"user_password": "smoke-test", "allow_copy": "false"}
    locked = request(base, "/api/protect", fields=protect, files=[("file", "merged.pdf", merged)])
    with pikepdf.open(io.BytesIO(locked), password="smoke-test") as pdf:
        assert pdf.is_encrypted and pdf.encryption.R == 6, "expected AES-256 (R6)"
    unlocked = request(base, "/api/unlock", fields={"password": "smoke-test"},
                       files=[("file", "locked.pdf", locked)])
    with pikepdf.open(io.BytesIO(unlocked)) as pdf:
        assert not pdf.is_encrypted and len(pdf.pages) == 16, "unlock failed"
    step("add and remove password (AES-256)", started)

    jobs_before = health(base)["parallel"]["parallel_jobs"]

    started = time.monotonic()
    compressed = request(base, "/api/compress", fields={"level": "strong"},
                         files=[("file", "merged.pdf", merged)])
    assert pages_of(compressed) == 16, "compress lost pages"
    assert len(compressed) <= len(merged), "compressed file is larger than the input"
    step(f"compress, 16 images ({len(merged) // 1024} KB -> {len(compressed) // 1024} KB)", started)

    started = time.monotonic()
    archive = request(base, "/api/convert/images", fields={"format": "jpg", "dpi": "72"},
                      files=[("file", "merged.pdf", merged)])
    with zipfile.ZipFile(io.BytesIO(archive)) as zipped:
        names = zipped.namelist()
        assert len(names) == 16, f"expected 16 page images, got {len(names)}"
        for name in names:
            Image.open(io.BytesIO(zipped.read(name))).verify()
    step("PDF -> images, 16 pages", started)

    started = time.monotonic()
    secret = text_pdf()
    # a regular expression runs in a separate (spawned) process: this proves it works when frozen
    found = json.loads(request(base, "/api/redact/preview",
                               fields={"terms": r"Ah\w+ Y\w+", "regex": "true"},
                               files=[("file", "secret.pdf", secret)]))
    assert len(found["matches"]) == 1, f"redaction search found {found['matches']!r}"
    match = found["matches"][0]
    boxes = [[match["page"], b["x0"], b["y0"], b["x1"], b["y1"]] for b in match["boxes"]]
    redacted = request(base, "/api/redact",
                       fields={"boxes": json.dumps(boxes),
                               "terms": json.dumps([{"page": 1, "text": match["text"]}])},
                       files=[("file", "secret.pdf", secret)])
    with pikepdf.open(io.BytesIO(redacted)) as pdf:
        shown = b" ".join(pikepdf.unparse_content_stream(
            pikepdf.parse_content_stream(pdf.pages[0])).split())
    assert b"Ahmet" not in shown and b"keep this line" in shown, "redaction left the text in"
    step("redact (search, content-stream surgery, verification)", started)

    started = time.monotonic()
    p12_password = "smoke-" + uuid.uuid4().hex
    p12 = throwaway_p12(p12_password)
    signed = request(base, "/api/sign/digital",
                     fields={"password": p12_password, "reason": "smoke test"},
                     files=[("file", "secret.pdf", secret), ("certificate", "smoke.p12", p12)])
    assert signed.startswith(secret), "the signature is not an incremental update of the input"
    report = json.loads(request(base, "/api/verify", files=[("file", "signed.pdf", signed)]))
    assert len(report["signatures"]) == 1, f"expected one signature, got {report!r}"
    found = report["signatures"][0]
    assert found["integrity"] == "valid" and found["coverage"] == "entire_file", found
    assert found["verdict"] == "untrusted" and found["trust_problem"] == "self_signed", found
    index = signed.index(b"/Type")  # a byte inside the signed range
    changed = signed[:index] + b"/Tyqe" + signed[index + 5:]
    broken = json.loads(request(base, "/api/verify", files=[("file", "changed.pdf", changed)]))
    assert broken["signatures"][0]["verdict"] == "invalid", "a changed file must not verify"
    step("digital signature (pyHanko): sign, verify (valid, untrusted), detect changes", started)

    started = time.monotonic()
    picture = request(base, "/api/sign/image", fields={"mode": "text", "name": "Ali Veli"})
    assert picture[1:4] == b"PNG", "typed signature is not a PNG"
    placements = json.dumps([{"page": 1, "x": 20, "y": 120, "w": 120, "h": 40}])
    stamped = request(base, "/api/sign/visual", fields={"placements": placements},
                      files=[("file", "secret.pdf", secret), ("image", "signature.png", picture)])
    assert pages_of(stamped) == 1 and len(stamped) > len(secret), "visual signature not stamped"
    step("visual signature (typed name stamped on the page)", started)

    pool = health(base)["parallel"]
    print(f"Worker pool after the parallel steps: {pool}", flush=True)
    if pool["broken"]:
        raise SystemExit("worker processes failed to start; the app fell back to a single process")
    if pool["parallel_jobs"] < jobs_before + 2:
        raise SystemExit("compress / PDF -> images did not run in worker processes")
    print("Smoke test passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
