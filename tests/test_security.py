from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader, PdfWriter
from pypdf.constants import UserAccessPermissions as Access

from pavrelio import i18n
from pavrelio.app import app, results
from pavrelio.conversion_service import pdf_to_docx, pdf_to_xlsx
from pavrelio.errors import PdfToolError
from pavrelio.pdf_service import compress_pdf, merge_pdfs, page_count
from pavrelio.security_service import decrypt_pdf, encrypt_pdf
from pavrelio.tools_service import read_metadata

ENCRYPTED = "Bu PDF parola korumalı. Önce parolayı kaldırın."


def make_pdf(pages: int = 2) -> bytes:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=200, height=260)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


@pytest.fixture
def client():
    app.state.desktop = False
    with TestClient(app) as test_client:
        yield test_client
    app.state.desktop = False
    results.clear()


def pdf_upload(data: bytes, name: str = "Report.pdf"):
    return {"file": (name, data, "application/pdf")}


def test_encrypt_decrypt_round_trip():
    protected = encrypt_pdf(make_pdf(3), "s3cret")
    reader = PdfReader(BytesIO(protected))
    assert reader.is_encrypted
    assert b"/AESV3" in protected  # AES-256
    assert reader.decrypt("s3cret")
    assert len(reader.pages) == 3

    unlocked = decrypt_pdf(protected, "s3cret")
    plain = PdfReader(BytesIO(unlocked))
    assert not plain.is_encrypted
    assert len(plain.pages) == 3


def test_permissions_are_applied():
    protected = encrypt_pdf(
        make_pdf(1), "open", "owner", allow_print=False, allow_copy=False, allow_modify=False
    )
    reader = PdfReader(BytesIO(protected))
    assert reader.decrypt("open")
    flags = reader.user_access_permissions
    assert not flags & Access.PRINT
    assert not flags & Access.EXTRACT
    assert not flags & Access.MODIFY

    open_all = PdfReader(BytesIO(encrypt_pdf(make_pdf(1), "open")))
    open_all.decrypt("open")
    assert open_all.user_access_permissions & Access.PRINT
    assert open_all.user_access_permissions & Access.EXTRACT
    assert open_all.user_access_permissions & Access.MODIFY


def test_owner_password_works_and_default_is_random():
    protected = encrypt_pdf(make_pdf(1), "open", "owner-pw")
    assert PdfReader(BytesIO(protected)).decrypt("owner-pw")
    default = PdfReader(BytesIO(encrypt_pdf(make_pdf(1), "open")))
    assert default.decrypt("open") == 1  # matched as the user password
    assert not PdfReader(BytesIO(encrypt_pdf(make_pdf(1), "open"))).decrypt("owner-pw")


def test_wrong_password_is_a_safe_error():
    protected = encrypt_pdf(make_pdf(1), "right")
    with pytest.raises(PdfToolError) as caught:
        decrypt_pdf(protected, "wrong")
    assert "wrong" not in str(caught.value)
    assert str(caught.value) == "Parola yanlış. Lütfen tekrar deneyin."


def test_decrypt_plain_pdf_is_rejected():
    with pytest.raises(PdfToolError, match="parola korumalı değil"):
        decrypt_pdf(make_pdf(1), "x")


def test_encrypt_validation():
    with pytest.raises(PdfToolError, match="boş olamaz"):
        encrypt_pdf(make_pdf(1), "")
    with pytest.raises(PdfToolError, match="128"):
        encrypt_pdf(make_pdf(1), "x" * 129)
    with pytest.raises(PdfToolError, match="parola korumalı"):
        encrypt_pdf(encrypt_pdf(make_pdf(1), "a"), "b")


def test_other_tools_report_encrypted_pdfs_clearly():
    protected = encrypt_pdf(make_pdf(2), "pw")
    for call in (
        lambda: page_count(protected),
        lambda: read_metadata(protected),
        lambda: merge_pdfs([protected, protected]),
        lambda: compress_pdf(protected),
        lambda: pdf_to_docx(protected),
        lambda: pdf_to_xlsx(protected),
    ):
        with pytest.raises(PdfToolError) as caught:
            call()
        assert str(caught.value) == ENCRYPTED


def test_error_and_suffix_translations():
    assert i18n.translate("Parola yanlış. Lütfen tekrar deneyin.", "en") == (
        "Incorrect password. Please try again."
    )
    assert i18n.translate(ENCRYPTED, "en") == (
        "This PDF is password protected. Remove the password first."
    )
    assert i18n.translate("Parola en fazla 128 karakter olabilir.", "en") == (
        "Passwords can be at most 128 characters."
    )
    for message in (
        "Bu PDF parola korumalı değil.",
        "Açma parolası boş olamaz.",
        "PDF parola ile korunamadı.",
        "PDF parolası kaldırılamadı.",
    ):
        assert i18n.known_message(message)
    assert i18n.suffix("korumali", "en") == "protected"
    assert i18n.suffix("parolasiz", "en") == "unlocked"


def test_protect_and_unlock_endpoints(client):
    response = client.post(
        "/api/protect",
        files=pdf_upload(make_pdf(2)),
        data={"user_password": "pw1", "allow_print": "false"},
        headers={"X-Lang": "en"},
    )
    assert response.status_code == 200
    assert "Report-protected.pdf" in response.headers["content-disposition"]
    reader = PdfReader(BytesIO(response.content))
    assert reader.is_encrypted
    assert reader.decrypt("pw1")
    assert not reader.user_access_permissions & Access.PRINT
    assert reader.user_access_permissions & Access.EXTRACT

    unlocked = client.post(
        "/api/unlock",
        files=pdf_upload(response.content, "Report.pdf"),
        data={"password": "pw1"},
        headers={"X-Lang": "en"},
    )
    assert unlocked.status_code == 200
    assert "Report-unlocked.pdf" in unlocked.headers["content-disposition"]
    assert not PdfReader(BytesIO(unlocked.content)).is_encrypted


def test_endpoint_filenames_in_turkish(client):
    response = client.post(
        "/api/protect", files=pdf_upload(make_pdf(1), "Rapor.pdf"), data={"user_password": "a"}
    )
    assert "Rapor-korumali.pdf" in response.headers["content-disposition"]
    unlocked = client.post(
        "/api/unlock", files=pdf_upload(response.content, "Rapor.pdf"), data={"password": "a"}
    )
    assert "Rapor-parolasiz.pdf" in unlocked.headers["content-disposition"]


def test_endpoint_errors_are_translated_and_do_not_echo_passwords(client):
    protected = encrypt_pdf(make_pdf(1), "right")
    wrong = client.post(
        "/api/unlock",
        files=pdf_upload(protected),
        data={"password": "hunter2-wrong"},
        headers={"X-Lang": "en"},
    )
    assert wrong.status_code == 422
    assert wrong.json()["detail"] == "Incorrect password. Please try again."
    assert "hunter2" not in wrong.text

    wrong_tr = client.post("/api/unlock", files=pdf_upload(protected), data={"password": "x"})
    assert wrong_tr.json()["detail"] == "Parola yanlış. Lütfen tekrar deneyin."

    plain = client.post("/api/unlock", files=pdf_upload(make_pdf(1)), data={"password": "x"})
    assert plain.status_code == 422
    assert plain.json()["detail"] == "Bu PDF parola korumalı değil."

    empty = client.post(
        "/api/protect",
        files=pdf_upload(make_pdf(1)),
        data={"user_password": ""},
        headers={"X-Lang": "en"},
    )
    assert empty.status_code == 422
    assert empty.json()["detail"] == "The open password cannot be empty."


def test_other_endpoints_reject_encrypted_pdfs(client):
    protected = encrypt_pdf(make_pdf(1), "pw")
    for path in ("/api/documents", "/api/compress", "/api/convert/word"):
        response = client.post(path, files=pdf_upload(protected), headers={"X-Lang": "en"})
        assert response.status_code == 422, path
        assert response.json()["detail"] == (
            "This PDF is password protected. Remove the password first."
        ), path
