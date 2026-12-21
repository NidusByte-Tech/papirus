"""Window geometry, automatic installation of external programs and in-app updates."""

import hashlib
import shlex
import threading

import pytest
from fastapi.testclient import TestClient

from papirus import dependencies, updates, winframe
from papirus.app import app

# ───────────── Window geometry (winframe) ─────────────


def test_maximized_window_fills_the_work_area_not_the_monitor():
    monitor = (0, 0, 1920, 1080)
    work = (0, 0, 1920, 1032)  # taskbar at the bottom
    assert winframe.maximized_rect(monitor, work) == ((0, 0), (1920, 1032))
    # Second monitor to the right, taskbar on the left: position is relative to the monitor.
    assert winframe.maximized_rect((1920, 0, 3840, 1080), (1968, 0, 3840, 1080)) == (
        (48, 0), (1872, 1080),
    )


def test_auto_hidden_taskbar_keeps_one_pixel_free():
    monitor = (0, 0, 1920, 1080)
    assert winframe.maximized_rect(monitor, monitor) == ((0, 0), (1920, 1079))


def test_window_is_centred_and_clipped_to_the_work_area():
    assert winframe.centered_rect((0, 0, 1920, 1040), 1120, 720) == (400, 160, 1120, 720)
    assert winframe.centered_rect((1920, 40, 3840, 1080), 1120, 720) == (2320, 200, 1120, 720)
    assert winframe.centered_rect((0, 0, 1024, 700), 1120, 720) == (0, 0, 1024, 700)


def test_window_has_no_resize_api():
    pytest.importorskip("webview")
    from papirus.desktop import DesktopApi

    assert not hasattr(DesktopApi, "window_resize")
    assert not hasattr(winframe, "start_resize")


# ───────────── External programs (dependencies) ─────────────


@pytest.fixture
def fake_deps(monkeypatch):
    """Four fake programs; ``present`` says which are installed, ``ran`` records commands."""
    present = {"libreoffice": True, "ghostscript": False, "browser": True, "tesseract": False}
    ran: list[list[str]] = []
    items = tuple(
        dependencies.Dependency(
            item.id, item.name, lambda refresh, key=item.id: present[key], item.winget,
            item.brew, item.apt, item.dnf, item.github_installer, item.url,
        )
        for item in dependencies.DEPENDENCIES
    )
    monkeypatch.setattr(dependencies, "DEPENDENCIES", items)
    monkeypatch.setattr(dependencies, "BY_ID", {item.id: item for item in items})
    monkeypatch.setattr(dependencies, "installer", lambda: "winget")
    monkeypatch.setattr(dependencies, "_winget", lambda: "winget.exe")
    monkeypatch.setattr(dependencies, "_states", {})
    monkeypatch.setattr(dependencies, "_worker", None)

    def run(argv, manager):
        ran.append(argv)
        package = argv[argv.index("--id") + 1]
        for item in items:
            if item.winget == package and package != "UB-Mannheim.TesseractOCR":
                present[item.id] = True  # Tesseract "installs" but is never found
        return None

    def from_github(repo, pattern):
        ran.append(["github", repo])
        present["ghostscript"] = True
        return None

    monkeypatch.setattr(dependencies, "_run", run)
    monkeypatch.setattr(dependencies, "_install_from_github", from_github)
    return present, ran


@pytest.fixture
def desktop_mode():
    app.state.desktop = True
    yield
    app.state.desktop = False


@pytest.fixture
def browser_mode():
    app.state.desktop = False
    yield


def wait_for_worker():
    worker = dependencies._worker
    if isinstance(worker, threading.Thread):
        worker.join(5)


def test_status_lists_every_program(fake_deps):
    body = dependencies.status()
    assert body["installer"] == "winget" and body["running"] is False
    assert [(item["id"], item["state"]) for item in body["items"]] == [
        ("libreoffice", "ready"), ("ghostscript", "missing"),
        ("browser", "ready"), ("tesseract", "missing"),
    ]


def test_missing_programs_are_installed_and_verified(fake_deps):
    present, ran = fake_deps
    started = dependencies.start()
    assert {item["id"]: item["state"] for item in started["items"]}["ghostscript"] in {
        "pending", "installing", "installed",
    }
    wait_for_worker()
    states = {item["id"]: (item["state"], item["error"]) for item in dependencies.status()["items"]}
    assert states["ghostscript"] == ("installed", None)
    assert states["tesseract"] == ("failed", "not-detected")
    assert states["libreoffice"] == ("ready", None)  # present programs are left alone
    assert ran[0] == ["github", "ArtifexSoftware/ghostpdl-downloads"]
    assert ran[1][ran[1].index("--id") + 1] == "UB-Mannheim.TesseractOCR"
    assert "--silent" in ran[1] and "--accept-package-agreements" in ran[1]


def test_only_the_requested_program_is_installed(fake_deps):
    _present, ran = fake_deps
    dependencies.start(["tesseract", "unknown"])
    wait_for_worker()
    assert len(ran) == 1 and "UB-Mannheim.TesseractOCR" in ran[0]


def test_without_a_package_manager_nothing_runs(fake_deps, monkeypatch):
    _present, ran = fake_deps
    monkeypatch.setattr(dependencies, "installer", lambda: None)
    dependencies.start()
    wait_for_worker()
    states = {item["id"]: item for item in dependencies.status()["items"]}
    assert states["ghostscript"]["error"] == "no-installer" and ran == []


def test_commands_never_use_a_shell():
    item = dependencies.BY_ID["browser"]
    assert dependencies.commands(item, "brew")[0][1:] == ["install", "--cask", "google-chrome"]
    assert dependencies.commands(item, "apt") == [
        ["pkexec", "apt-get", "install", "-y", "chromium"],
        ["pkexec", "apt-get", "install", "-y", "chromium-browser"],
    ]
    assert dependencies.commands(item, "dnf") == [["pkexec", "dnf", "install", "-y", "chromium"]]
    assert dependencies.commands(item, "unknown") == []


def test_dependencies_api(fake_deps, desktop_mode):
    with TestClient(app) as client:
        body = client.get("/api/dependencies").json()
        assert len(body["items"]) == 4 and body["can_install"] is True
        # Every program has its own download page as the fallback.
        assert all(item["url"].startswith("https://") for item in body["items"])
        started = client.post("/api/dependencies/install", data={"ids": "ghostscript"})
        assert started.status_code == 202
    wait_for_worker()
    assert fake_deps[0]["ghostscript"] is True


def test_programs_are_never_installed_from_the_browser_mode(fake_deps, browser_mode):
    with TestClient(app) as client:
        assert client.get("/api/dependencies").json()["can_install"] is False
        response = client.post("/api/dependencies/install", data={"ids": "ghostscript"})
        assert response.status_code == 422
    assert fake_deps[1] == [] and dependencies._worker is None


def test_no_package_manager_means_no_automatic_installation(fake_deps, desktop_mode, monkeypatch):
    monkeypatch.setattr(dependencies, "installer", lambda: None)
    with TestClient(app) as client:
        assert client.get("/api/dependencies").json()["can_install"] is False


# ───────────── Diagnostics ─────────────

def test_diagnostics_report_and_log(fake_deps, tmp_path, monkeypatch):
    import logging

    from papirus import diagnostics

    monkeypatch.setattr(diagnostics, "data_dir", lambda: tmp_path)
    logger = logging.getLogger("papirus")
    before = list(logger.handlers)
    try:
        diagnostics.setup_logging()
        diagnostics.setup_logging()  # a second call adds no second handler
        assert len(logger.handlers) == len(before) + 1
        logging.getLogger("papirus.dependencies").warning("Ghostscript was not installed")
        with TestClient(app) as client:
            text = client.get("/api/diagnostics").json()["text"]
    finally:
        for handler in logger.handlers[:]:
            if handler not in before:
                logger.removeHandler(handler)
                handler.close()
    assert text.startswith("Papirus ") and "Package manager: winget" in text
    assert "Ghostscript: missing" in text and "Ghostscript was not installed" in text
    assert diagnostics.log_file().is_file()


def test_diagnostics_hide_the_home_folder(monkeypatch):
    from pathlib import Path

    from papirus import diagnostics

    monkeypatch.setattr(Path, "home", classmethod(lambda cls: Path("C:/Users/someone")))
    assert diagnostics._private(f"x {Path('C:/Users/someone')}/a.log") == "x ~/a.log"


# ───────────── Updates ─────────────

RELEASE = {
    "tag_name": "v99.0.0",
    "html_url": "https://github.com/NidusByte-Tech/papirus/releases/tag/v99.0.0",
    "assets": [
        {"name": "Papirus-99.0.0-windows-x64-setup.exe", "size": 3,
         "browser_download_url": "https://github.com/NidusByte-Tech/papirus/releases/download/v99.0.0/Papirus-99.0.0-windows-x64-setup.exe"},
        {"name": "Papirus-99.0.0-macos-arm64.dmg", "size": 3,
         "browser_download_url": "https://github.com/x/y/z.dmg"},
        {"name": "SHA256SUMS.txt", "size": 100,
         "browser_download_url": "https://github.com/NidusByte-Tech/papirus/releases/download/v99.0.0/SHA256SUMS.txt"},
    ],
}


def test_asset_for_this_platform_is_picked(monkeypatch):
    package, sums = updates.pick_assets(RELEASE, "-windows-x64-setup.exe")
    assert package["name"].endswith("setup.exe") and sums["name"] == "SHA256SUMS.txt"
    assert updates.pick_assets(RELEASE, None)[0] is None
    assert updates.asset_suffix("windows") == "-windows-x64-setup.exe"
    assert updates.asset_suffix("macos").endswith(".dmg")
    # Release file names come from scripts/build.py: macos-arm64 / macos-x86_64.
    monkeypatch.setattr(updates.platform, "machine", lambda: "x86_64")
    assert updates.asset_suffix("macos") == "-macos-x86_64.dmg"
    monkeypatch.setattr(updates.platform, "machine", lambda: "arm64")
    assert updates.asset_suffix("macos") == "-macos-arm64.dmg"
    assert updates.asset_suffix("appimage").endswith(".AppImage")
    assert updates.asset_suffix("none") is None


def test_source_runs_cannot_update_themselves():
    assert updates.install_mode() is None  # tests never run frozen


def test_check_reports_an_installable_update(monkeypatch):
    monkeypatch.setattr(updates, "_fetch_latest", lambda timeout=5.0: RELEASE)
    monkeypatch.setattr(updates, "asset_suffix", lambda mode=None: "-windows-x64-setup.exe")
    result = updates.check_for_update(force=True)
    assert result["update_available"] is True and result["can_install"] is True
    monkeypatch.setattr(updates, "asset_suffix", lambda mode=None: None)
    assert updates.check_for_update(force=True)["can_install"] is False


def test_checksum_lines_are_matched_exactly():
    digest = hashlib.sha256(b"abc").hexdigest()
    text = f"{'0' * 64}  other.exe\n{digest}  Papirus-setup.exe\n{digest} *star.exe\nbad line\n"
    assert updates.expected_hash(text, "Papirus-setup.exe") == digest
    assert updates.expected_hash(text, "star.exe") == digest
    assert updates.expected_hash(text, "missing.exe") is None


def test_downloads_only_from_github():
    with pytest.raises(ValueError):
        updates._download_url({"browser_download_url": "https://evil.example/setup.exe"})
    assert updates._download_url(RELEASE["assets"][0]).startswith("https://github.com/")


def test_install_is_refused_when_unsupported(monkeypatch):
    monkeypatch.setattr(updates, "_job", {"state": "idle", "progress": 0.0, "error": None})
    assert updates.start_install() == {"state": "failed", "progress": 0.0, "error": "unsupported"}


def test_wrong_checksum_deletes_the_package(monkeypatch, tmp_path):
    monkeypatch.setattr(updates, "_job", {"state": "downloading", "progress": 0.0, "error": None})
    monkeypatch.setattr(updates, "_updates_dir", lambda: tmp_path)
    launched = []
    monkeypatch.setattr(updates, "_launch", lambda mode, package: launched.append(package))

    class Response:
        def __init__(self, data):
            self.data = [data, b""]

        def read(self, size=-1):
            return self.data.pop(0)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    name = RELEASE["assets"][0]["name"]
    sums = f"{'1' * 64}  {name}\n".encode()
    answers = iter([Response(sums), Response(b"new")])
    monkeypatch.setattr(updates.urllib.request, "urlopen", lambda *a, **k: next(answers))
    updates._install("windows", {"package": RELEASE["assets"][0], "sums": RELEASE["assets"][2]})
    assert updates.job_status()["state"] == "failed" and updates.job_status()["error"] == "checksum"
    assert launched == [] and not (tmp_path / name).exists()

    good = f"{hashlib.sha256(b'new').hexdigest()}  {name}\n".encode()
    answers = iter([Response(good), Response(b"new")])
    monkeypatch.setattr(updates.urllib.request, "urlopen", lambda *a, **k: next(answers))
    updates._install("windows", {"package": RELEASE["assets"][0], "sums": RELEASE["assets"][2]})
    assert updates.job_status()["state"] == "installing" and launched == [tmp_path / name]


def test_appimage_replace_script(monkeypatch, tmp_path):
    target = tmp_path / "Papirus.AppImage"
    monkeypatch.setenv("APPIMAGE", str(target))
    script = updates.replace_script("appimage", tmp_path / "new.AppImage", 4242)
    new, old = shlex.quote(str(tmp_path / "new.AppImage")), shlex.quote(str(target))
    assert "kill -0 4242" in script and f"mv -f {new} {old}" in script


def test_update_install_endpoint_needs_the_desktop_app():
    app.state.desktop = False
    with TestClient(app) as client:
        response = client.post("/api/update/install")
        assert response.status_code == 422
        assert client.get("/api/update/status").json()["state"] in {
            "idle", "failed", "downloading", "verifying", "installing",
        }


def test_ghostscript_installer_needs_a_published_digest():
    digest = "a" * 64
    release = {"assets": [
        {"name": "gs10081w32.exe", "browser_download_url": "https://github.com/a/b/gs10081w32.exe",
         "digest": f"sha256:{digest}"},
        {"name": "gs10081w64.exe", "browser_download_url": "https://github.com/a/b/gs10081w64.exe",
         "digest": f"sha256:{digest}"},
    ]}
    pattern = dependencies.BY_ID["ghostscript"].github_installer[1]
    assert dependencies.pick_installer(release, pattern) == (
        "gs10081w64.exe", "https://github.com/a/b/gs10081w64.exe", digest,
    )
    release["assets"][1]["digest"] = ""
    assert dependencies.pick_installer(release, pattern) is None
    release["assets"][1].update(digest=f"sha256:{digest}", browser_download_url="https://x.test/g.exe")
    assert dependencies.pick_installer(release, pattern) is None
