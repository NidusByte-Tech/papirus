import os
from io import BytesIO
from zipfile import ZipFile

import pikepdf
import pytest
from PIL import Image
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from pavrelio import workers
from pavrelio.pdf_service import compress_pdf
from pavrelio.tools_service import pdf_to_images


def image_pdf(pages: int = 4) -> bytes:
    buffer = BytesIO()
    sheet = canvas.Canvas(buffer, pagesize=(300, 300))
    for number in range(pages):
        noise = Image.effect_noise((400, 400), 60 + number).convert("RGB")
        sheet.drawImage(ImageReader(noise), 10, 10, 280, 280)
        sheet.drawString(10, 5, f"page {number + 1}")
        sheet.showPage()
    sheet.save()
    return buffer.getvalue()


@pytest.fixture
def force_parallel(monkeypatch):
    monkeypatch.setattr(workers, "MIN_PARALLEL_ITEMS", 1)
    monkeypatch.setenv("PAVRELIO_WORKERS", "2")
    yield
    workers.shutdown(wait=True)


def _pid(chunk):
    return [os.getpid()]


def test_small_inputs_stay_serial():
    assert not workers.should_parallelize(workers.MIN_PARALLEL_ITEMS - 1)


def test_worker_count_is_bounded(monkeypatch):
    monkeypatch.delenv("PAVRELIO_WORKERS", raising=False)
    assert 1 <= workers.worker_count() <= workers.MAX_WORKERS
    monkeypatch.setenv("PAVRELIO_WORKERS", "99")
    assert workers.worker_count() == workers.MAX_WORKERS
    monkeypatch.setenv("PAVRELIO_WORKERS", "1")
    assert not workers.should_parallelize(1000)


def test_split_chunks_cover_everything_once():
    chunks = workers.split_chunks(list(range(10)), 3)
    assert sorted(x for chunk in chunks for x in chunk) == list(range(10))
    assert len(workers.split_chunks([1, 2], 8)) == 2


def test_parallel_images_match_serial(monkeypatch):
    document = image_pdf(5)
    monkeypatch.setenv("PAVRELIO_WORKERS", "1")
    expected = pdf_to_images(document, "png", 72, "all")
    monkeypatch.setattr(workers, "MIN_PARALLEL_ITEMS", 1)
    monkeypatch.setenv("PAVRELIO_WORKERS", "2")
    try:
        actual = pdf_to_images(document, "png", 72, "all")
    finally:
        workers.shutdown(wait=True)
    assert workers._broken is False
    assert actual[1] == expected[1] == "zip"
    with ZipFile(BytesIO(actual[0])) as a, ZipFile(BytesIO(expected[0])) as b:
        assert a.namelist() == b.namelist() == [f"{n:02d}.png" for n in range(1, 6)]
        assert all(a.read(name) == b.read(name) for name in a.namelist())


def test_parallel_compress_matches_serial(monkeypatch):
    document = image_pdf(4)
    monkeypatch.setenv("PAVRELIO_WORKERS", "1")
    expected = compress_pdf(document, "strong")
    assert len(expected) < len(document)
    monkeypatch.setattr(workers, "MIN_PARALLEL_ITEMS", 1)
    monkeypatch.setenv("PAVRELIO_WORKERS", "2")
    try:
        actual = compress_pdf(document, "strong")
    finally:
        workers.shutdown(wait=True)
    assert workers._broken is False
    assert actual == expected
    with pikepdf.open(BytesIO(actual)) as pdf:
        assert len(pdf.pages) == 4
        assert all(page.images for page in pdf.pages)


def test_fallback_when_processes_cannot_start(monkeypatch):
    def refuse():
        raise OSError("no processes here")

    monkeypatch.setattr(workers, "_get_executor", refuse)
    monkeypatch.setattr(workers, "MIN_PARALLEL_ITEMS", 1)
    monkeypatch.setenv("PAVRELIO_WORKERS", "2")
    monkeypatch.setattr(workers, "_broken", False)
    document = image_pdf(3)
    try:
        result = pdf_to_images(document, "jpg", 72, "all")
        assert workers._broken is True
        assert result[1] == "zip"
        with ZipFile(BytesIO(result[0])) as archive:
            assert len(archive.namelist()) == 3
        assert len(compress_pdf(document, "light")) < len(document)
    finally:
        monkeypatch.setattr(workers, "_broken", False)


def test_task_errors_propagate_instead_of_falling_back(monkeypatch):
    def boom(chunk):
        raise ValueError("task failed")

    monkeypatch.setenv("PAVRELIO_WORKERS", "1")
    with pytest.raises(ValueError, match="task failed"):
        workers.run_chunks(boom, [[1], [2]], parallel=False)


def test_pool_shuts_down_cleanly(force_parallel):
    results = workers.run_chunks(_pid, [[1], [2]])
    assert len(results) == 2
    assert all(pid != os.getpid() for [pid] in results)  # really ran in child processes
    workers.shutdown(wait=True)
    assert workers._executor is None



_ORPHAN_SCRIPT = """
import os, sys, time
from pavrelio import workers

if __name__ == "__main__":
    os.environ["PAVRELIO_WORKERS"] = "2"
    pids = workers.run_chunks(workers_pid, [[0], [1], [2], [3]])
    print(",".join(str(p) for p in sorted({p for chunk in pids for p in chunk})), flush=True)
    time.sleep(120)  # killed by the test long before this
"""


def test_workers_exit_when_the_app_is_killed(tmp_path):
    """A crashed/killed app must not leave idle worker processes behind."""
    import subprocess
    import sys
    import time

    from pavrelio.spool import _pid_alive

    script = tmp_path / "orphan.py"
    script.write_text(
        "from tests_helpers_orphan import workers_pid\n" + _ORPHAN_SCRIPT, encoding="utf-8"
    )
    (tmp_path / "tests_helpers_orphan.py").write_text(
        "import os\n\ndef workers_pid(chunk):\n    return [os.getpid() for _ in chunk]\n",
        encoding="utf-8",
    )
    app = subprocess.Popen(
        [sys.executable, str(script)], cwd=tmp_path, stdout=subprocess.PIPE, text=True,
        env={**__import__("os").environ, "PYTHONPATH": str(tmp_path)},
    )
    try:
        line = app.stdout.readline().strip()
        worker_pids = [int(pid) for pid in line.split(",") if pid]
        assert worker_pids and app.pid not in worker_pids
        assert all(_pid_alive(pid) for pid in worker_pids)
    finally:
        app.kill()  # like Task Manager / kill -9: no atexit, no pool shutdown
        app.wait()
    deadline = time.monotonic() + 15
    while any(_pid_alive(pid) for pid in worker_pids) and time.monotonic() < deadline:
        time.sleep(0.2)
    assert not any(_pid_alive(pid) for pid in worker_pids), "worker processes outlived the app"
