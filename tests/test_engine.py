import re
from io import BytesIO

import pikepdf
import pytest
from pypdf import PdfReader, PdfWriter
from pypdf.constants import UserAccessPermissions as Access

from pavrelio import engine
from pavrelio.errors import PdfToolError
from pavrelio.pdf_service import compose_pdfs, merge_pdfs, organize_pdf, page_count, split_pdf
from pavrelio.security_service import decrypt_pdf, encrypt_pdf


def make_pdf(pages: int, width: int = 100) -> bytes:
    writer = PdfWriter()
    for number in range(pages):
        writer.add_blank_page(width=width + number, height=200)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def break_startxref(data: bytes) -> bytes:
    """Point ``startxref`` at a bogus offset, like a file that was edited or truncated badly."""
    return re.sub(rb"startxref\s+\d+", b"startxref\n99999999", data)


def test_helper_really_breaks_the_xref_pointer():
    broken = break_startxref(make_pdf(2))
    assert b"99999999" in broken


def test_damaged_xref_is_recovered_for_page_count_and_merge():
    broken = break_startxref(make_pdf(3))
    assert page_count(broken) == 3
    merged = merge_pdfs([broken, make_pdf(2, 300)])
    widths = [int(page.mediabox.width) for page in PdfReader(BytesIO(merged)).pages]
    assert widths == [100, 101, 102, 300, 301]


def test_truncated_file_is_recovered():
    data = make_pdf(4)
    truncated = data[: data.rindex(b"startxref")]
    assert page_count(truncated) == 4


def test_garbage_is_a_safe_error():
    with pytest.raises(PdfToolError, match="geçerli veya okunabilir"):
        page_count(b"%PDF-1.7 this is not a pdf at all")
    with pytest.raises(PdfToolError, match="boş"):
        engine.open_pdf(b"")


def test_engine_errors_use_existing_messages():
    protected = encrypt_pdf(make_pdf(1), "pw")
    with pytest.raises(PdfToolError) as caught:
        engine.open_pdf(protected)
    assert str(caught.value) == engine.ENCRYPTED_MESSAGE
    with pytest.raises(PdfToolError) as caught:
        engine.open_pdf(protected, "nope")
    assert str(caught.value) == engine.WRONG_PASSWORD_MESSAGE
    with engine.open_pdf(protected, "pw", allow_encrypted=True) as pdf:
        assert len(pdf.pages) == 1


def test_output_is_deterministic_and_uses_object_streams():
    first = merge_pdfs([make_pdf(3), make_pdf(2)])
    assert merge_pdfs([make_pdf(3), make_pdf(2)]) == first
    assert b"/ObjStm" in first


def test_linearize_option():
    with engine.open_pdf(make_pdf(2)) as pdf:
        data = engine.save_pdf(pdf, linearize=True)
    with pikepdf.open(BytesIO(data)) as result:
        assert result.is_linearized


def test_encryption_is_aes256_with_matching_permissions():
    protected = encrypt_pdf(
        make_pdf(1), "open", "owner", allow_print=False, allow_copy=False, allow_modify=False
    )
    with pikepdf.open(BytesIO(protected), password="open") as pdf:
        assert pdf.encryption.R == 6 and pdf.encryption.bits == 256
        allowed = pdf.allow
        assert not (allowed.print_lowres or allowed.print_highres)
        # QPDF always leaves the accessibility bit set for AES-256 (PDF 2.0 deprecated
        # blocking screen readers); only the copy bit is cleared.
        assert not allowed.extract
        assert not (
            allowed.modify_other or allowed.modify_annotation
            or allowed.modify_form or allowed.modify_assembly
        )
    # Same bits the previous pypdf implementation produced.
    reader = PdfReader(BytesIO(protected))
    reader.decrypt("open")
    flags = reader.user_access_permissions
    for bit in (Access.PRINT, Access.PRINT_TO_REPRESENTATION, Access.EXTRACT,
                Access.MODIFY, Access.ADD_OR_MODIFY,
                Access.FILL_FORM_FIELDS, Access.ASSEMBLE_DOC):
        assert not flags & bit


def test_each_permission_is_independent():
    protected = encrypt_pdf(make_pdf(1), "open", allow_print=False)
    with pikepdf.open(BytesIO(protected), password="open") as pdf:
        assert not pdf.allow.print_highres
        assert pdf.allow.extract and pdf.allow.modify_other


def test_decrypt_with_owner_password_and_round_trip():
    protected = encrypt_pdf(make_pdf(2), "open", "owner")
    unlocked = decrypt_pdf(protected, "owner")
    with pikepdf.open(BytesIO(unlocked)) as pdf:
        assert not pdf.is_encrypted and len(pdf.pages) == 2


def test_duplicates_and_rotation_stay_independent():
    result = compose_pdfs([make_pdf(2)], "1:1@90; 1:1; 1:1@270; 1:2")
    rotations = [page.rotation for page in PdfReader(BytesIO(result)).pages]
    assert rotations == [90, 0, 270, 0]
    assert len(PdfReader(BytesIO(organize_pdf(make_pdf(3), "1,1,1"))).pages) == 3


def test_split_of_damaged_file():
    from zipfile import ZipFile

    with ZipFile(BytesIO(split_pdf(break_startxref(make_pdf(4)), "1-2;3-4"))) as archive:
        assert len(archive.namelist()) == 2
