import pytest

pytest.importorskip("webview")

from papirus.app import results  # noqa: E402
from papirus.desktop import DesktopApi  # noqa: E402


class FakeWindow:
    def __init__(self, selection):
        self.selection = selection
        self.calls = []

    def create_file_dialog(self, dialog_type, **kwargs):
        self.calls.append(kwargs)
        return self.selection


def test_save_result_writes_file_and_adds_extension(tmp_path):
    key = results.put(b"%PDF-1.7 data", "Rapor-birlestirilmis.pdf")
    window = FakeWindow((str(tmp_path / "çıktı"),))
    api = DesktopApi()
    api.bind(window)

    outcome = api.save_result(key)

    assert outcome == {"saved": True, "path": str(tmp_path / "çıktı.pdf"), "name": "çıktı.pdf"}
    assert (tmp_path / "çıktı.pdf").read_bytes() == b"%PDF-1.7 data"
    assert window.calls[0]["save_filename"] == "Rapor-birlestirilmis.pdf"
    assert results.get(key) is None  # handed off, memory released


def test_cancelled_dialog_keeps_result(tmp_path):
    key = results.put(b"data", "a.pdf")
    api = DesktopApi()
    api.bind(FakeWindow(None))
    assert api.save_result(key) == {"saved": False}
    assert results.pop(key) is not None


def test_reveal_only_allows_saved_paths(tmp_path):
    api = DesktopApi()
    other = tmp_path / "x.pdf"
    other.write_bytes(b"x")
    assert api.reveal(str(other)) is False
    assert api.open(str(other)) is False


def test_unknown_result_reports_error():
    api = DesktopApi()
    api.bind(FakeWindow(None))
    assert api.save_result("missing")["saved"] is False


def test_open_external_only_allows_project_links(monkeypatch):
    import webbrowser

    opened = []
    monkeypatch.setattr(webbrowser, "open", lambda url: opened.append(url) or True)
    api = DesktopApi()
    assert api.open_external("https://buymeacoffee.com/berksemerci") is True
    assert api.open_external("https://github.com/NidusByte-Tech/papirus/releases/latest") is True
    assert api.open_external("https://evil.example/") is False
    assert api.open_external("file:///etc/passwd") is False
    assert opened == [
        "https://buymeacoffee.com/berksemerci",
        "https://github.com/NidusByte-Tech/papirus/releases/latest",
    ]
