"""Native desktop shell: runs the local API in a thread and shows it in a webview."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import uvicorn

from . import __version__, winframe
from .app import app, results
from .paths import data_dir

APP_NAME = "Papirus"
WINDOW_SIZE = (1120, 720)
MIN_SIZE = (900, 600)
EXTERNAL_URL_PREFIXES = (
    "https://buymeacoffee.com/berksemerci",
    "https://github.com/NidusByte-Tech/papirus",
)

_FILE_TYPES = {
    "pdf": "PDF belgesi (*.pdf)",
    "zip": "ZIP arşivi (*.zip)",
    "docx": "Word belgesi (*.docx)",
    "xlsx": "Excel çalışma kitabı (*.xlsx)",
    "pptx": "PowerPoint sunusu (*.pptx)",
}


def downloads_dir() -> Path:
    candidate = Path.home() / "Downloads"
    return candidate if candidate.is_dir() else Path.home()


def resource_path(*parts: str) -> Path:
    return Path(__file__).parent.joinpath(*parts)


class DesktopApi:
    """Methods exposed to JavaScript as ``window.pywebview.api``."""

    def __init__(self) -> None:
        self._window = None
        self._last_dir = downloads_dir()
        self._saved_paths: set[str] = set()

    def bind(self, window) -> None:
        self._window = window

    def version(self) -> str:
        return __version__

    def save_result(self, result_id: str) -> dict[str, object]:
        import webview

        item = results.get(result_id)
        if item is None:
            return {"saved": False, "error": "Sonuç artık bellekte değil. İşlemi tekrarlayın."}
        extension = Path(item.name).suffix.lstrip(".").lower()
        file_types = tuple(
            filter(None, (_FILE_TYPES.get(extension), "Tüm dosyalar (*.*)"))
        )
        selection = self._window.create_file_dialog(
            webview.FileDialog.SAVE,
            directory=str(self._last_dir),
            save_filename=item.name,
            file_types=file_types,
        )
        if not selection:
            return {"saved": False}
        target = Path(selection if isinstance(selection, str) else selection[0])
        if extension and target.suffix.lower() != f".{extension}":
            target = target.with_name(f"{target.name}.{extension}")
        try:
            item.blob.copy_to(target)  # large results are copied from their temp file
        except OSError as exc:
            return {"saved": False, "error": f"Dosya kaydedilemedi: {exc.strerror or exc}"}
        results.pop(result_id)  # also deletes the temp file, if any
        self._last_dir = target.parent
        self._saved_paths.add(str(target))
        return {"saved": True, "path": str(target), "name": target.name}

    def reveal(self, path: str) -> bool:
        """Show a file that this app saved in the system file manager."""
        if path not in self._saved_paths or not Path(path).exists():
            return False
        if sys.platform == "win32":
            subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", path])
        else:
            subprocess.Popen(["xdg-open", str(Path(path).parent)])
        return True

    def open(self, path: str) -> bool:
        """Open a file that this app saved with its default application."""
        if path not in self._saved_paths or not Path(path).exists():
            return False
        if sys.platform == "win32":
            os.startfile(path)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])
        return True

    def open_external(self, url: str) -> bool:
        """Open one of the app's own web links (donations, releases) in the system browser."""
        if not url.startswith(EXTERNAL_URL_PREFIXES):
            return False
        import webbrowser

        return webbrowser.open(url)

    # Our own window frame (Windows only; elsewhere the system frame stays).
    def window_frame(self) -> dict[str, bool]:
        return {"custom": winframe.ENABLED, "maximized": winframe.is_maximized(self._window)}

    def window_minimize(self) -> None:
        self._window.minimize()

    def window_toggle_maximize(self) -> bool:
        return winframe.toggle_maximize(self._window)

    def window_close(self) -> None:
        self._window.destroy()

    def window_move(self) -> None:
        winframe.start_move(self._window)


def start_server(host: str, port: int) -> uvicorn.Server:
    config = uvicorn.Config(
        app,
        host=host,
        port=port,
        log_level="warning",
        lifespan="off",
        access_log=False,
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="papirus-server", daemon=True)
    thread.start()
    deadline = time.monotonic() + 15
    while not server.started:
        if not thread.is_alive() or time.monotonic() > deadline:
            raise RuntimeError("Yerel servis başlatılamadı.")
        time.sleep(0.03)
    return server


def webview_available() -> bool:
    try:
        import webview  # noqa: F401
    except Exception:
        return False
    return True


def run_desktop(host: str, port: int, debug: bool = False) -> None:
    import webview

    app.state.desktop = True
    server = start_server(host, port)
    api = DesktopApi()
    window = webview.create_window(
        APP_NAME,
        f"http://{host}:{port}/",
        js_api=api,
        width=WINDOW_SIZE[0],
        height=WINDOW_SIZE[1],
        min_size=MIN_SIZE,
        background_color="#f9f6ee",
        text_select=True,
        frameless=winframe.ENABLED,
        # Fixed size everywhere. Windows: winframe removes the resize border itself (and keeps
        # maximize / Snap); macOS and Linux: the system frame without resizing.
        resizable=winframe.ENABLED,
        easy_drag=False,
    )
    api.bind(window)
    if winframe.ENABLED:
        # Runs on the UI thread before the window first appears: it opens already centred.
        window.events.before_show += lambda: winframe.prepare(window, *WINDOW_SIZE)
    # Windows and macOS take the icon from the .exe / .app bundle; only GTK/Qt need a file.
    icon = resource_path("static", "app-icon.png")
    use_icon = sys.platform.startswith("linux") and icon.exists()
    try:
        webview.start(
            debug=debug,
            private_mode=False,
            storage_path=str(data_dir() / "webview"),
            icon=str(icon) if use_icon else None,
        )
    finally:
        server.should_exit = True
