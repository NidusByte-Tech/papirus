from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader, PdfWriter

from pavrelio.app import app, output_name, results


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


def pdf_file(name: str = "Rapor Ünlü.pdf", pages: int = 2):
    return (name, make_pdf(pages), "application/pdf")


def test_health_reports_version(client):
    body = client.get("/api/health").json()
    assert body["status"] == "ok"
    assert body["desktop"] is False


def test_rejects_non_local_host_header(client):
    response = client.get("/api/health", headers={"Host": "evil.example"})
    assert response.status_code == 400


def test_document_preview_flow(client):
    registered = client.post("/api/documents", files={"file": pdf_file(pages=3)}).json()
    assert registered["pages"] == 3
    thumb = client.get(f"/api/documents/{registered['id']}/pages/2/thumbnail?width=120")
    assert thumb.status_code == 200
    assert thumb.headers["content-type"] == "image/jpeg"
    assert thumb.content[:3] == b"\xff\xd8\xff"

    missing_page = client.get(f"/api/documents/{registered['id']}/pages/9/thumbnail")
    assert missing_page.status_code == 422

    assert client.delete(f"/api/documents/{registered['id']}").status_code == 204
    gone = client.get(f"/api/documents/{registered['id']}/pages/1/thumbnail?width=300")
    assert gone.status_code == 404


def test_merge_uses_source_name_and_utf8_filename(client):
    response = client.post(
        "/api/merge",
        files=[("files", pdf_file()), ("files", pdf_file("ikinci.pdf", 1))],
    )
    assert response.status_code == 200
    disposition = response.headers["content-disposition"]
    assert 'filename="Rapor-Unlu-birlestirilmis.pdf"' in disposition
    assert "filename*=UTF-8''Rapor%20%C3%9Cnl%C3%BC-birlestirilmis.pdf" in disposition
    assert len(PdfReader(BytesIO(response.content)).pages) == 3
    assert "x-result-id" not in response.headers


def test_desktop_mode_keeps_result_for_native_save(client):
    app.state.desktop = True
    response = client.post("/api/compress", files={"file": pdf_file()}, data={"level": "light"})
    assert response.status_code == 200
    stored = results.get(response.headers["x-result-id"])
    assert stored is not None
    assert stored.name == "Rapor Ünlü-sikistirilmis.pdf"
    assert stored.data == response.content


def test_invalid_pdf_returns_friendly_error(client):
    response = client.post(
        "/api/page-count", files={"file": ("bozuk.pdf", b"not a pdf", "application/pdf")}
    )
    assert response.status_code == 422
    assert "PDF" in response.json()["detail"]


@pytest.mark.parametrize(
    ("source", "suffix", "extension", "expected"),
    [
        ("a/b/fatura.pdf", "", "docx", "fatura.docx"),
        (None, "bolumler", "zip", "belge-bolumler.zip"),
        ('kötü:ad*?".pdf', "x", "pdf", "kötü-ad-x.pdf"),
    ],
)
def test_output_name(source, suffix, extension, expected):
    assert output_name(source, suffix, extension) == expected


def test_startup_files_are_served(client, tmp_path):
    path = tmp_path / "açılış.pdf"
    path.write_bytes(make_pdf(1))
    app.state.startup_files = [path]
    try:
        assert client.get("/api/startup-files").json() == [{"index": 0, "name": "açılış.pdf"}]
        assert client.get("/api/startup-files/0").content == path.read_bytes()
        assert client.get("/api/startup-files/1").status_code == 404
    finally:
        app.state.startup_files = []


def test_static_assets_are_revalidated(client):
    """Stale cached CSS/JS must not survive an app update next to a new index.html."""
    response = client.get("/static/style.css")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-cache"
    etag = response.headers.get("etag")
    assert etag
    assert client.get("/static/style.css", headers={"If-None-Match": etag}).status_code == 304


def test_other_websites_cannot_use_the_api(client):
    """A form on any website can POST to 127.0.0.1 without a preflight (CSRF): refuse it."""
    pdf = ("a.pdf", b"%PDF-1.4\n", "application/pdf")
    attempts = [
        {"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"},
        {"Sec-Fetch-Site": "cross-site"},
        {"Sec-Fetch-Site": "same-site"},
        {"Origin": "null"},
        {"Origin": "http://127.0.0.1:9999"},  # another local port is another origin
    ]
    for headers in attempts:
        response = client.post("/api/page-count", files={"file": pdf}, headers=headers)
        assert response.status_code == 403, headers
        english = client.post(
            "/api/merge", files={"files": pdf}, headers={**headers, "X-Lang": "en"}
        )
        assert english.status_code == 403
        assert english.json()["detail"] == "This action can only be made from the app's own window."
    assert client.delete("/api/documents/x", headers=attempts[0]).status_code == 403
    # reads stay open (they change nothing; the browser keeps the response from the other site)
    assert client.get("/api/health", headers=attempts[0]).status_code == 200


def test_the_app_window_and_local_scripts_can_use_the_api(client):
    ok = [
        {"Origin": "http://testserver", "Sec-Fetch-Site": "same-origin"},
        {"Sec-Fetch-Site": "none"},  # typed into the address bar / opened by the app itself
        {},  # curl, scripts, the smoke test
    ]
    for headers in ok:
        response = client.post(
            "/api/page-count", files={"file": ("a.pdf", b"not a pdf", "application/pdf")},
            headers=headers,
        )
        assert response.status_code == 422, headers  # reached the endpoint (invalid PDF)
