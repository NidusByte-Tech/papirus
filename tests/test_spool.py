"""Large files: RAM below the spool threshold, a private temp folder above it."""

import asyncio
import os
import subprocess
import sys
import time
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfReader, PdfWriter
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from papirus import app as app_module
from papirus import spool
from papirus.app import app, documents, results
from papirus.errors import PdfToolError
from papirus.pdf_service import compress_pdf, merge_pdfs, split_pdf
from papirus.spool import Blob, SpoolWriter
from papirus.store import MemoryStore
from papirus.tools_service import images_to_pdf, pdf_to_images


def make_pdf(pages: int = 2, offset: int = 0) -> bytes:
    writer = PdfWriter()
    for number in range(pages):
        writer.add_blank_page(width=200 + offset + number, height=260)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def image_pdf(pages: int = 3) -> bytes:
    buffer = BytesIO()
    sheet = canvas.Canvas(buffer, pagesize=(300, 300))
    for number in range(pages):
        noise = Image.effect_noise((400, 400), 60 + number).convert("RGB")
        sheet.drawImage(ImageReader(noise), 10, 10, 280, 280)
        sheet.showPage()
    sheet.save()
    return buffer.getvalue()


def page_widths(data: bytes) -> list[int]:
    return [int(page.mediabox.width) for page in PdfReader(BytesIO(data)).pages]


@pytest.fixture
def tiny_spool(monkeypatch):
    """Every test PDF is above the threshold, so it is spooled to disk."""
    spool.cleanup()
    monkeypatch.setattr(spool, "SPOOL_THRESHOLD", 100)
    yield
    spool.cleanup()


@pytest.fixture
def client(tiny_spool):
    app.state.desktop = False
    results.clear()
    documents.clear()  # other test modules may leave some open
    with TestClient(app) as test_client:
        yield test_client
    app.state.desktop = False
    results.clear()
    documents.clear()


def pdf_file(name: str = "a.pdf", pages: int = 2, offset: int = 0):
    return (name, make_pdf(pages, offset), "application/pdf")


# ───────────── Threshold ─────────────

def test_small_blobs_stay_in_ram(monkeypatch):
    spool.cleanup()
    monkeypatch.setattr(spool, "SPOOL_THRESHOLD", 1000)
    writer = SpoolWriter()
    writer.write(b"a" * 1000)  # exactly at the threshold: still memory
    blob = writer.finish()
    assert blob.in_memory
    assert blob.ram_size == 1000 and blob.disk_size == 0
    assert blob.read() == b"a" * 1000
    assert spool.spool_files() == []
    spool.cleanup()


def test_large_blobs_go_to_disk_and_are_deleted_on_close(tiny_spool):
    writer = SpoolWriter()
    writer.write(b"x" * 60)
    assert not writer.on_disk
    writer.write(b"y" * 60)  # crosses the threshold: rolls over, keeping the content
    assert writer.on_disk
    writer.seek(0, 2)
    writer.write(b"z")
    blob = writer.finish()
    assert not blob.in_memory
    assert blob.ram_size == 0 and blob.disk_size == 121 == blob.size
    path = blob.path
    assert path.parent == spool.spool_dir()
    assert path.read_bytes() == b"x" * 60 + b"y" * 60 + b"z"
    assert blob.read() == path.read_bytes()
    blob.close()
    assert not path.exists()
    blob.close()  # idempotent


def test_memory_blob_path_is_materialised_and_removed(tiny_spool):
    blob = Blob.from_bytes(b"hello")
    path = blob.path
    assert path.read_bytes() == b"hello"
    blob.close()
    assert not path.exists()
    assert blob.read() == b"hello"


def test_spool_file_names_are_random_and_private(tiny_spool):
    first, second = spool.new_path(), spool.new_path()
    assert first.name != second.name and len(first.stem) == 32
    assert first.parent.name.startswith(f"papirus-{os.getpid()}-")
    if os.name == "posix":
        assert (first.parent.stat().st_mode & 0o777) == 0o700
        assert (first.stat().st_mode & 0o777) == 0o600


# ───────────── Limit enforced while streaming ─────────────

class FakeUpload:
    def __init__(self, data: bytes) -> None:
        self._stream = BytesIO(data)
        self.reads = 0
        self.closed = False

    async def read(self, size: int = -1) -> bytes:
        self.reads += 1
        return self._stream.read(size)

    async def close(self) -> None:
        self.closed = True


def test_limit_is_enforced_while_streaming_and_leaves_nothing(tiny_spool, monkeypatch):
    monkeypatch.setattr(spool, "CHUNK_SIZE", 64)
    upload = FakeUpload(b"p" * 1000)
    with pytest.raises(PdfToolError, match="sınırını aşıyor"):
        asyncio.run(
            spool.store_upload(
                upload, 300, lambda: PdfToolError("Dosya boyutu 2 GB sınırını aşıyor.")
            )
        )
    assert upload.reads < 10  # stopped right after the limit, did not read the whole body
    assert upload.closed
    assert spool.spool_files() == []


def test_upload_at_the_limit_is_accepted(tiny_spool, monkeypatch):
    monkeypatch.setattr(spool, "CHUNK_SIZE", 64)
    blob = asyncio.run(spool.store_upload(FakeUpload(b"q" * 300), 300, RuntimeError))
    assert blob.size == 300 and not blob.in_memory
    blob.close()


def test_endpoint_rejects_a_file_over_the_limit_and_keeps_no_temp_file(client, monkeypatch):
    monkeypatch.setattr(app_module, "MAX_FILE_SIZE", 3000)
    oversized = make_pdf(2) + b"\n%" + b"x" * 3000
    for url in ("/api/page-count", "/api/documents", "/api/compress"):
        response = client.post(url, files={"file": ("big.pdf", oversized, "application/pdf")})
        assert response.status_code == 422, url
        assert response.json()["detail"] == "Dosya boyutu 2 GB sınırını aşıyor."
    english = client.post(
        "/api/page-count",
        files={"file": ("big.pdf", oversized, "application/pdf")},
        headers={"X-Lang": "en"},
    )
    assert english.json()["detail"] == "The file is larger than the 2 GB limit."
    assert spool.spool_files() == []
    assert len(documents) == 0


def test_declared_body_size_is_refused_before_it_is_stored(client, monkeypatch):
    monkeypatch.setattr(app_module, "MAX_FILE_SIZE", 1000)
    body = make_pdf(1) + b"\n%" + b"x" * (1024 * 1024 + 2000)
    response = client.post("/api/page-count", files={"file": ("big.pdf", body, "application/pdf")})
    assert response.status_code == 422
    assert spool.spool_files() == []


def test_memory_bound_tools_have_a_lower_limit(client, monkeypatch):
    monkeypatch.setattr(app_module, "MEMORY_BOUND_LIMIT", 3000)
    big = make_pdf(1) + b"\n%" + b"x" * 4000
    response = client.post("/api/convert/word", files={"file": ("a.pdf", big, "application/pdf")})
    assert response.status_code == 422
    assert response.json()["detail"] == "Bu araç en fazla 0 MB boyutundaki dosyalarla çalışır."
    assert spool.spool_files() == []


# ───────────── Temp files are gone after every request ─────────────

def assert_clean() -> None:
    assert spool.spool_files() == []


def test_requests_leave_no_temp_files(client):
    one, two = pdf_file("a.pdf", 3), pdf_file("b.pdf", 2, 50)

    merged = client.post("/api/merge", files=[("files", one), ("files", two)])
    assert merged.status_code == 200
    assert page_widths(merged.content) == [200, 201, 202, 250, 251]
    assert_clean()

    assert client.post("/api/page-count", files={"file": one}).json() == {"pages": 3}
    assert_clean()

    organized = client.post("/api/organize", files=[("files", one)], data={"pages": "1:3; 1:1"})
    assert page_widths(organized.content) == [202, 200]
    assert_clean()

    split = client.post("/api/split", files={"file": one}, data={"groups": "1-2;3"})
    with ZipFile(BytesIO(split.content)) as archive:
        assert archive.namelist() == ["a-bolum-01.pdf", "a-bolum-02.pdf"]
    assert_clean()

    compressed = client.post("/api/compress", files={"file": one}, data={"level": "light"})
    assert compressed.status_code == 200
    assert compressed.headers["x-original-size"] == str(len(one[1]))
    assert len(PdfReader(BytesIO(compressed.content)).pages) == 3
    assert_clean()

    protected = client.post("/api/protect", files={"file": one}, data={"user_password": "pw"})
    assert protected.status_code == 200
    unlocked = client.post(
        "/api/unlock", files={"file": ("p.pdf", protected.content, "application/pdf")},
        data={"password": "pw"},
    )
    assert len(PdfReader(BytesIO(unlocked.content)).pages) == 3
    assert_clean()

    meta = client.post("/api/metadata", files={"file": one}, data={"title": "T"})
    assert PdfReader(BytesIO(meta.content)).metadata.title == "T"
    assert_clean()

    stamp = client.post("/api/stamp", files={"file": one}, data={"page_numbers": "true"})
    assert stamp.status_code == 200
    assert_clean()

    images = client.post("/api/convert/images", files={"file": one}, data={"dpi": "72"})
    with ZipFile(BytesIO(images.content)) as archive:
        assert len(archive.namelist()) == 3
    single = client.post(
        "/api/convert/images", files={"file": one}, data={"dpi": "72", "pages": "1"}
    )
    assert single.content[:4] == b"\x89PNG"
    assert_clean()

    picture = BytesIO()
    Image.new("RGB", (60, 40), "red").save(picture, format="PNG")
    pdf = client.post(
        "/api/images-to-pdf", files=[("files", ("x.png", picture.getvalue(), "image/png"))]
    )
    assert len(PdfReader(BytesIO(pdf.content)).pages) == 1
    assert_clean()

    broken = ("b.pdf", b"nope" * 50, "application/pdf")
    failed = client.post("/api/merge", files=[("files", one), ("files", broken)])
    assert failed.status_code == 422
    assert_clean()


def test_document_is_spooled_until_it_is_forgotten(client):
    registered = client.post("/api/documents", files={"file": pdf_file(pages=3)}).json()
    assert registered["pages"] == 3
    (stored,) = spool.spool_files()  # the registered document, and nothing else
    assert documents.get(registered["id"]).blob.path == stored
    thumb = client.get(f"/api/documents/{registered['id']}/pages/2/thumbnail?width=120")
    assert thumb.status_code == 200 and thumb.content[:3] == b"\xff\xd8\xff"
    assert len(spool.spool_files()) == 1

    assert client.delete(f"/api/documents/{registered['id']}").status_code == 204
    assert_clean()


def test_desktop_result_stays_on_disk_until_it_is_saved(client, tmp_path):
    app.state.desktop = True
    response = client.post("/api/compress", files={"file": pdf_file(pages=3)})
    stored = results.get(response.headers["x-result-id"])
    assert not stored.blob.in_memory
    (kept,) = spool.spool_files()
    assert kept == stored.blob.path
    assert stored.data == response.content

    target = tmp_path / "saved.pdf"
    stored.blob.copy_to(target)
    assert target.read_bytes() == response.content
    results.pop(response.headers["x-result-id"])
    assert_clean()


def test_desktop_save_dialog_copies_disk_results(client, tmp_path):
    pytest.importorskip("webview")
    from papirus.desktop import DesktopApi

    class Window:
        def create_file_dialog(self, *_args, **_kwargs):
            return (str(tmp_path / "out"),)

    app.state.desktop = True
    response = client.post("/api/merge", files=[("files", pdf_file()), ("files", pdf_file())])
    api = DesktopApi()
    api.bind(Window())
    outcome = api.save_result(response.headers["x-result-id"])
    assert outcome["saved"] is True
    assert (tmp_path / "out.pdf").read_bytes() == response.content
    assert_clean()


def test_startup_file_larger_than_threshold_is_streamed(client, tmp_path):
    path = tmp_path / "büyük.pdf"
    path.write_bytes(make_pdf(4))
    app.state.startup_files = [path]
    try:
        response = client.get("/api/startup-files/0")
        assert response.content == path.read_bytes()
        assert response.headers["content-type"] == "application/pdf"
        assert response.headers["cache-control"] == "no-store"
        assert path.exists()  # the user's own file is never touched
        monkey = pytest.MonkeyPatch()
        monkey.setattr(app_module, "MAX_FILE_SIZE", 10)
        try:
            assert client.get("/api/startup-files/0").status_code == 422
        finally:
            monkey.undo()
    finally:
        app.state.startup_files = []
    assert_clean()


# ───────────── Store budgets and eviction ─────────────

def disk_blob(size: int) -> Blob:
    writer = SpoolWriter()
    writer.write(b"d" * size)
    blob = writer.finish()
    assert not blob.in_memory
    return blob


def test_eviction_deletes_spool_files(tiny_spool):
    store = MemoryStore(max_bytes=10_000, max_items=2)
    blobs = [disk_blob(200) for _ in range(3)]
    paths = [blob.path for blob in blobs]
    keys = [store.put(blob, f"{n}.pdf") for n, blob in enumerate(blobs)]
    assert store.get(keys[0]) is None
    assert not paths[0].exists() and paths[1].exists() and paths[2].exists()
    store.pop(keys[1])
    assert not paths[1].exists()
    store.clear()
    assert_clean()


def test_ram_budget_ignores_disk_backed_items(tiny_spool):
    store = MemoryStore(max_bytes=500, max_items=10)
    big = store.put(disk_blob(5_000), "big.pdf")  # far above the RAM budget, but on disk
    small = store.put(b"s" * 300, "small.pdf")
    assert store.get(big) is not None and store.get(small) is not None
    store.put(b"t" * 300, "other.pdf")  # RAM now over budget: the oldest RAM item goes
    assert store.get(small) is None
    assert store.get(big) is not None  # evicting it would not free any RAM
    store.clear()
    assert_clean()


def test_disk_budget_and_newest_item_always_stays(tiny_spool):
    store = MemoryStore(max_bytes=500, max_items=10, max_disk_bytes=1_000)
    first = store.put(disk_blob(600), "1.pdf")
    second = store.put(disk_blob(600), "2.pdf")
    assert store.get(first) is None and store.get(second) is not None
    huge = store.put(disk_blob(5_000), "huge.pdf")  # alone above the budget: still kept
    assert store.get(huge) is not None and store.get(second) is None
    store.clear()
    assert_clean()


def test_pop_keeps_memory_data_readable():
    store = MemoryStore(max_bytes=1000)
    key = store.put(b"abc", "a.pdf")
    item = store.pop(key)
    assert item.data == b"abc"


# ───────────── Stale folders and exit cleanup ─────────────

def make_run_folder(base: Path, name: str, marker: bool = True) -> Path:
    folder = base / name
    folder.mkdir()
    if marker:
        (folder / spool.MARKER).write_text("x")
    (folder / "leftover.bin").write_bytes(b"secret")
    return folder


def test_stale_cleanup_only_touches_our_folders(tmp_path):
    dead = make_run_folder(tmp_path, "papirus-4000001-abcd1234")
    live_recent = make_run_folder(tmp_path, "papirus-4000002-abcd1234")
    live_old = make_run_folder(tmp_path, "papirus-4000003-abcd1234")
    no_marker = make_run_folder(tmp_path, "papirus-4000004-abcd1234", marker=False)
    odd_name = make_run_folder(tmp_path, "papirus-backup")
    other_app = make_run_folder(tmp_path, "someone-else-4000001-abcd1234")
    plain_file = tmp_path / "papirus-4000005-abcd1234"
    plain_file.write_bytes(b"not a folder")

    now = time.time()
    old = now - 3 * 24 * 3600
    for path in (live_old, live_old / "leftover.bin", live_old / spool.MARKER):
        os.utime(path, (old, old))

    removed = spool.remove_stale(
        tmp_path, now=now, alive=lambda pid: pid in {4000002, 4000003, 4000004}
    )

    assert sorted(path.name for path in removed) == [
        "papirus-4000001-abcd1234", "papirus-4000003-abcd1234",
    ]
    assert not dead.exists() and not live_old.exists()
    assert live_recent.exists() and (live_recent / "leftover.bin").exists()
    assert no_marker.exists() and odd_name.exists() and other_app.exists()
    assert plain_file.read_bytes() == b"not a folder"


def test_stale_cleanup_never_removes_the_current_run(monkeypatch, tmp_path):
    """Never in the real temp folder: "no process is alive" would delete the files of every
    other Papirus running on this computer."""
    mine = make_run_folder(tmp_path, "papirus-4000006-abcd1234")
    other = make_run_folder(tmp_path, "papirus-4000007-abcd1234")
    monkeypatch.setattr(spool, "_dir", mine)
    assert spool.remove_stale(tmp_path, alive=lambda pid: False) == [other]
    assert mine.is_dir()


def test_stale_cleanup_ignores_missing_base(tmp_path):
    assert spool.remove_stale(tmp_path / "missing") == []


def test_folder_is_removed_when_the_process_exits(tmp_path):
    code = (
        "from papirus import spool\n"
        "path = spool.new_path()\n"
        "path.write_bytes(b'data')\n"
        "print(spool.spool_dir())\n"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    folder = Path(out.stdout.strip())
    assert folder.name.startswith("papirus-")
    assert not folder.exists()


def test_crashed_run_is_cleaned_at_next_start():
    code = (
        "import os\n"
        "from papirus import spool\n"
        "spool.new_path().write_bytes(b'data')\n"
        "print(spool.spool_dir(), flush=True)\n"
        "os._exit(0)\n"  # skips atexit, like a crash
    )
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    crashed = Path(out.stdout.strip())
    assert crashed.is_dir()
    spool.cleanup()
    spool.spool_dir()  # the next start removes the dead run's folder
    assert not crashed.exists()
    spool.cleanup()


# ───────────── Disk-backed services (round trips) ─────────────

def test_disk_backed_merge_split_compress_round_trip(tiny_spool):
    files = []
    for data in (make_pdf(3), make_pdf(2, 50)):
        path = spool.new_path(".pdf")
        path.write_bytes(data)
        files.append(path)

    merged = merge_pdfs(files, spool=True)
    assert not merged.in_memory
    assert page_widths(merged.read()) == [200, 201, 202, 250, 251]
    assert merged.read() == merge_pdfs([make_pdf(3), make_pdf(2, 50)])  # same bytes as RAM path

    parts = split_pdf(merged.path, "1-2;3-5", "m", spool=True)
    with ZipFile(parts.path) as archive:
        assert archive.namelist() == ["m-bolum-01.pdf", "m-bolum-02.pdf"]
        assert len(PdfReader(BytesIO(archive.read("m-bolum-02.pdf"))).pages) == 3
    parts.close()

    document = image_pdf(4)
    big = Blob.from_bytes(document)
    path = big.path
    squeezed = compress_pdf(path, "strong", spool=True)
    assert squeezed.size < len(document)
    assert len(PdfReader(BytesIO(squeezed.read())).pages) == 4
    assert squeezed.read() == compress_pdf(document, "strong")
    squeezed.close()

    plain = compress_pdf(make_pdf(2), "light")  # nothing to gain: the input comes back
    assert plain == make_pdf(2)
    unchanged_path = merged.path
    unchanged = compress_pdf(unchanged_path, "light", spool=True)
    assert unchanged.read() == unchanged_path.read_bytes()
    assert unchanged.path != unchanged_path  # an independent copy, so each can be deleted
    unchanged.close()
    assert unchanged_path.exists()
    for blob in (merged, big):
        blob.close()


def test_disk_backed_pdf_to_images_and_images_to_pdf(tiny_spool, tmp_path):
    source = tmp_path / "scan.pdf"
    source.write_bytes(image_pdf(3))
    archive, extension = pdf_to_images(source, "png", 72, "all", spool=True)
    assert extension == "zip" and not archive.in_memory
    with ZipFile(archive.path) as zipped:
        assert zipped.namelist() == ["01.png", "02.png", "03.png"]
        expected = pdf_to_images(source.read_bytes(), "png", 72, "all")[0]
    with ZipFile(BytesIO(expected)) as reference:
        assert reference.read("02.png") == ZipFile(archive.path).read("02.png")
    archive.close()
    assert spool.spool_files() == []  # scratch folder is gone as well

    picture = tmp_path / "p.png"
    Image.new("RGB", (80, 60), "blue").save(picture)
    result = images_to_pdf([("p.png", picture)], spool=True)
    assert not result.in_memory
    assert len(PdfReader(BytesIO(result.read())).pages) == 1
    result.close()
    assert spool.spool_files() == []


def test_as_path_reuses_existing_files_and_cleans_its_copies(tiny_spool, tmp_path):
    existing = tmp_path / "x.pdf"
    existing.write_bytes(b"1")
    with spool.as_path(existing) as path:
        assert path == existing
    with spool.as_path(b"data") as copy:
        assert copy.read_bytes() == b"data" and copy.parent == spool.spool_dir()
    assert not copy.exists()


def test_upload_hook_redirects_starlette_temp_files(tiny_spool):
    from starlette import formparsers

    assert formparsers.SpooledTemporaryFile is spool._upload_tempfile
    handle = formparsers.SpooledTemporaryFile(max_size=1)
    handle.write(b"z" * 500)  # above the injected threshold: rolls over inside our folder
    assert handle._rolled
    assert spool.spool_dir() in Path(handle.name).parents if isinstance(handle.name, str) else True
    handle.close()
    assert spool.spool_files() == []
