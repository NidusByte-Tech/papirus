"""Interface language packs (#40)."""

import json
import re

import pytest
import test_batch
from test_batch import make_pdf

from papirus import i18n, languages
from papirus.errors import PdfToolError

client = test_batch.client  # the same fixture (TestClient + leftover-temp-file check)

PLACEHOLDER = re.compile(r"\{\w+\}")
GROUP = re.compile(r"\\\d")


@pytest.fixture(autouse=True)
def user_folder(tmp_path, monkeypatch):
    """Imported packs go to a temporary folder; the registry is rebuilt around every test."""
    monkeypatch.setattr(languages, "directory", lambda: tmp_path / "languages")
    languages.reload()
    yield tmp_path / "languages"
    languages.reload()


def pack_doc(**changes):
    doc = {
        "format": languages.FORMAT, "version": 1, "code": "xx", "name": "Testisch",
        "english_name": "Testish",
        "ui": {"app.title": "Testtitel"},
        "errors": {"The PDF file is empty.": "XX leer."},
        "suffixes": {"sikistirilmis": "klein"},
        "server": {"step": "S{n}: {message}"},
    }
    doc.update(changes)
    return doc


# ───────────── The shipped German pack ─────────────

def shipped_de() -> dict:
    return json.loads((languages.BUILTIN_DIR / "de.json").read_text(encoding="utf-8"))


def test_german_pack_ships_and_loads_whole():
    raw = shipped_de()
    pack = languages.get("de")
    assert pack is not None and pack.builtin and pack.name == "Deutsch"
    # Nothing in the shipped file is dropped by the checks.
    assert len(pack.ui) == len(raw["ui"]) > 1000
    assert len(pack.errors) == len(raw["errors"]) == len(i18n.english_templates())
    assert set(pack.suffixes) == i18n.suffix_tags()
    assert pack.server["step"] == "Schritt {n}: {message}"


def test_german_error_group_refs_match_english():
    for english, german in shipped_de()["errors"].items():
        assert sorted(GROUP.findall(english)) == sorted(GROUP.findall(german)), english


def test_every_language_message_has_an_english_translation():
    for message in (
        languages.INVALID_PACK, languages.RESERVED_CODE, languages.BUILTIN_PACK,
        languages.NOT_FOUND, languages.TOO_BIG,
    ):
        assert i18n.translate(message, "en") != message


# ───────────── Checking ─────────────

def test_parse_drops_unsafe_and_unknown_entries():
    pack = languages.parse(pack_doc(
        ui={"ok": "fine", "html": "<b>bold</b>", "bad key!": "x", "ctrl": "a\x07b", "num": 3},
        errors={"The PDF file is empty.": "ok", "Not a real template.": "x",
                "Page \\1 was not found.": "Seite \\2"},
        suffixes={"sikistirilmis": "../evil", "kirpildi": "zugeschnitten", "unknown": "x"},
        server={"step": "no placeholders", "other": "{n}"},
    ))
    assert pack.ui == {"ok": "fine"}
    assert pack.errors == {"The PDF file is empty.": "ok"}
    assert pack.suffixes == {"kirpildi": "zugeschnitten"}
    assert pack.server == {}


@pytest.mark.parametrize("changes", [
    {"format": "other"}, {"version": 2}, {"code": "EN-us!"}, {"code": "tr"}, {"code": "en"},
    {"ui": []}, {"name": "<script>"}, {"name": ""},
])
def test_parse_refuses_broken_documents(changes):
    with pytest.raises(ValueError):
        languages.parse(pack_doc(**changes))


def test_install_refuses_bad_files():
    with pytest.raises(PdfToolError) as error:
        languages.install(b"not json")
    assert str(error.value) == languages.INVALID_PACK
    with pytest.raises(PdfToolError) as error:
        languages.install(json.dumps(pack_doc(code="en")).encode())
    assert str(error.value) == languages.RESERVED_CODE
    with pytest.raises(PdfToolError) as error:
        languages.install(b" " * (languages.MAX_PACK_BYTES + 1))
    assert str(error.value) == languages.TOO_BIG


# ───────────── Language detection and server texts ─────────────

def test_language_detection():
    assert i18n.language(None) == "tr"
    assert i18n.language("en") == "en"
    assert i18n.language("de") == "de"
    assert i18n.language("de-DE,de;q=0.9") == "de"
    assert i18n.language("fr") == "tr"  # no such pack


def test_translate_and_suffix_with_a_pack():
    assert i18n.translate("3. sayfa bulunamadı.", "de") == "Seite 3 wurde nicht gefunden."
    german = i18n.translate("PDF dosyası boş.", "de")
    assert german == shipped_de()["errors"]["The PDF file is empty."]
    assert i18n.suffix("sikistirilmis", "de") == "komprimiert"


def test_pack_falls_back_to_english(user_folder):
    languages.install(json.dumps(pack_doc()).encode())
    assert i18n.translate("PDF dosyası boş.", "xx") == "XX leer."
    assert i18n.translate("Dosya bulunamadı.", "xx") == "File not found."
    assert i18n.suffix("sikistirilmis", "xx") == "klein"
    assert i18n.suffix("kirpildi", "xx") == "cropped"


# ───────────── API ─────────────

def test_api_list_get_install_delete(client, user_folder):
    listed = client.get("/api/languages").json()["languages"]
    assert [row["code"] for row in listed] == ["de"]
    assert listed[0]["removable"] is False

    got = client.get("/api/languages/de").json()
    assert got["name"] == "Deutsch" and got["ui"]["nav.automation"] == "Stapelverarbeitung"
    assert client.get("/api/languages/zz").status_code == 404

    response = client.post(
        "/api/languages", files={"file": ("xx.json", json.dumps(pack_doc()), "application/json")},
    )
    assert response.status_code == 200, response.text
    assert response.json()["installed"] == "xx"
    assert (user_folder / "xx.json").is_file()
    assert {row["code"] for row in client.get("/api/languages").json()["languages"]} == {
        "de", "xx",
    }

    assert client.delete("/api/languages/xx").status_code in (200, 204)
    assert not (user_folder / "xx.json").exists()
    refused = client.delete("/api/languages/de", headers={"X-Lang": "en"})
    assert refused.status_code >= 400
    assert "cannot be deleted" in refused.json()["detail"]


def test_api_user_pack_overrides_builtin(client):
    doc = shipped_de()
    doc["name"] = "Deutsch (eigen)"
    client.post("/api/languages", files={"file": ("de.json", json.dumps(doc), "application/json")})
    row = client.get("/api/languages").json()["languages"][0]
    assert row["name"] == "Deutsch (eigen)" and row["overrides_builtin"] and row["removable"]


def test_api_install_refuses_cross_origin(client, user_folder):
    response = client.post(
        "/api/languages", files={"file": ("xx.json", json.dumps(pack_doc()), "application/json")},
        headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"},
    )
    assert response.status_code >= 400
    assert not (user_folder / "xx.json").exists()


def test_api_template(client):
    body = client.get("/api/languages/template?code=de").json()
    assert body["code"] == "de"
    assert set(body["errors"]) == set(i18n.english_templates())
    assert body["server"]["step"].startswith("Schritt")
    blank = client.get("/api/languages/template").json()
    assert blank["code"] == "" and blank["errors"]["The PDF file is empty."] == (
        "The PDF file is empty."
    )


def test_api_errors_and_output_names_in_german(client):
    response = client.post(
        "/api/compress", files={"file": ("bericht.pdf", b"", "application/pdf")},
        headers={"X-Lang": "de"},
    )
    assert response.status_code >= 400
    detail = response.json()["detail"]
    assert detail in shipped_de()["errors"].values(), detail


def test_batch_step_errors_in_german(client):
    response = test_batch.start(
        client, "pipeline", [("a.pdf", make_pdf())],
        {"steps": [{"operation": "repair", "options": {}},
                   {"operation": "rotate", "options": {"angle": 45}}]},
        lang="de",
    )
    assert response.status_code == 422
    assert response.json()["detail"] == "Schritt 2: Ungültiger Drehwinkel: 45"


def test_german_pack_covers_every_interface_text():
    """A text added to the interface must be added to the shipped German pack as well."""
    import re
    from pathlib import Path

    static = Path(languages.__file__).parent / "static"
    entry = re.compile(r'^\s*"([A-Za-z0-9_.\-]+)":\s*"(.+)",?\s*$', re.M)
    keys = {
        key
        for path in static.glob("*i18n*.js")
        for key, _text in entry.findall(path.read_text(encoding="utf-8"))
    }
    assert len(keys) > 1000
    missing = sorted(keys - set(shipped_de()["ui"]))
    assert missing == []
