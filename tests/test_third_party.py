from fastapi.testclient import TestClient

from papirus import third_party
from papirus.app import app

WINDOWS_TESSERACT_LIBS = [
    "libLerc.dll", "libarchive-13.dll", "libb2-1.dll", "libbrotlicommon.dll",
    "libbrotlidec.dll", "libbz2-1.dll", "libcurl-4.dll", "libdeflate.dll", "libexpat-1.dll",
    "libgcc_s_seh-1.dll", "libgif-7.dll", "libiconv-2.dll", "libidn2-0.dll", "libintl-8.dll",
    "libjbig-0.dll", "libjpeg-8.dll", "libleptonica-6.dll", "liblz4.dll", "liblzma-5.dll",
    "libopenjp2-7.dll", "libpng16-16.dll", "libpsl-5.dll", "libsharpyuv-0.dll",
    "libssh2-1.dll", "libstdc++-6.dll", "libtesseract-5.dll", "libtiff-6.dll",
    "libunistring-5.dll", "libwebp-7.dll", "libwebpmux-3.dll", "libwinpthread-1.dll",
    "libzstd.dll", "zlib1.dll", "tesseract.exe",
]


def test_every_referenced_standard_text_exists():
    for _pattern, info in third_party.NATIVE_LIBRARIES:
        for identifier in info["spdx"]:
            assert (third_party.LICENSE_DIR / f"{identifier}.txt").is_file(), identifier


def test_windows_ocr_libraries_are_all_licensed():
    components, unknown = third_party.native_library_components(WINDOWS_TESSERACT_LIBS)
    assert unknown == []
    names = {component.name for component in components}
    assert {"Tesseract OCR", "Leptonica", "JBIG-KIT", "GNU libiconv"} <= names


def test_unknown_library_fails_strict_inventory():
    try:
        third_party.build_inventory(["libmystery-1.dll"], strict=True)
    except third_party.InventoryError as error:
        assert "libmystery-1.dll" in str(error)
    else:
        raise AssertionError("strict inventory accepted an unknown library")


def test_python_dependencies_all_have_license_texts():
    inventory = third_party.build_inventory(["libtesseract-5.dll"], strict=True)
    python = [c for c in inventory["components"] if c["kind"] == "python"]
    assert python, "no python packages found"
    assert all(component["texts"] for component in python)
    assert {"fastapi", "pypdf", "reportlab"} <= {c["name"].lower() for c in python}


def test_notices_text_has_index_and_appendix(tmp_path):
    inventory = third_party.build_inventory(["libtesseract-5.dll"])
    json_path, text_path = third_party.write_inventory(tmp_path, inventory)
    text = text_path.read_text(encoding="utf-8")
    assert "Tesseract OCR — Apache-2.0" in text
    assert "Appendix: standard license texts" in text
    assert "# Apache-2.0" in text
    assert json_path.is_file()


def test_licenses_endpoint_lists_components_without_texts():
    with TestClient(app) as client:
        body = client.get("/api/licenses").json()
    assert body["app"]["license"] == "GPL-3.0-only"
    assert "GNU GENERAL PUBLIC LICENSE" in body["app_license"]
    assert any(component["name"] == "Python" for component in body["components"])
    assert "standard_texts" not in body
    for component in body["components"]:
        assert set(component) == {"name", "version", "kind", "license", "url", "spdx"}


def test_platform_packages_without_license_files_are_covered():
    for name in ["PySide6", "PySide6_Addons", "PySide6_WebEngine", "shiboken6", "pyobjc-core",
                 "pyobjc-framework-Security", "proxy_tools"]:
        assert third_party.python_override(name), name
    license_name, texts = third_party.python_override("PySide6_Essentials")
    assert license_name == "LGPL-3.0-only"
    assert texts == ["LGPL-3.0-only", "GPL-3.0-only"]
    assert third_party.python_override("requests") is None


def test_copyleft_gate_rejects_the_old_windows_ocr_libraries():
    try:
        third_party.build_inventory(WINDOWS_TESSERACT_LIBS, strict=True)
    except third_party.InventoryError as error:
        message = str(error)
        assert "JBIG-KIT" in message and "GNU libiconv" in message
        assert "GCC runtime" not in message  # covered by the runtime library exception
    else:
        raise AssertionError("copyleft libraries were accepted")


def test_copyleft_gate_platform_rules():
    qt = third_party.Component("Qt 6 (including Qt WebEngine / Chromium)", "LGPL-3.0-only")
    nettle = third_party.Component("libnettle8 3.7.3", "see copyright file",
                                   note="Debian/Ubuntu package libnettle8; source: …")
    stdcpp = third_party.Component("libstdc++6 12.3.0", "see copyright file",
                                   note="Debian/Ubuntu package libstdc++6; source: …")
    assert third_party.copyleft_violations([qt, stdcpp], "linux") == []
    assert third_party.copyleft_violations([qt], "win32") != []
    assert third_party.copyleft_violations([nettle], "linux") != []


def test_copyleft_gate_allows_papirus_own_native_module():
    gpl = {"title": "LICENSE", "text": third_party.standard_text("GPL-3.0-only")}
    own = third_party.Component("papirus-native", "GPL-3.0-only", texts=[gpl])
    other = third_party.Component("someone-else", "GPL-3.0-only", texts=[gpl])
    assert third_party.copyleft_violations([own], "win32") == []
    assert third_party.copyleft_violations([other], "win32") != []


def test_vcpkg_components_read_copyright_and_spdx(tmp_path):
    import json

    for port, version, license_name in [("tesseract", "5.5.4", "Apache-2.0"),
                                        ("leptonica", "1.87.0", "NOASSERTION")]:
        folder = tmp_path / "share" / port
        folder.mkdir(parents=True)
        (folder / "copyright").write_text(f"{port} copyright text", encoding="utf-8")
        (folder / "vcpkg.spdx.json").write_text(json.dumps({"packages": [
            {"versionInfo": version, "licenseConcluded": license_name}]}), encoding="utf-8")
    (tmp_path / "share" / "vcpkg-cmake").mkdir()
    (tmp_path / "share" / "vcpkg-cmake" / "copyright").write_text("x", encoding="utf-8")

    components = {c.name: c for c in third_party.vcpkg_components(tmp_path)}
    assert set(components) == {"Tesseract OCR (tesseract)", "Leptonica (leptonica)"}
    assert components["Tesseract OCR (tesseract)"].license == "Apache-2.0"
    assert components["Leptonica (leptonica)"].license == "BSD-2-Clause"  # from the mapping
    assert components["Leptonica (leptonica)"].version == "1.87.0"
    assert third_party.copyleft_violations(list(components.values()), "win32") == []


def test_classify_bundled_binaries(tmp_path):
    import sys
    from pathlib import Path

    import PIL

    pil_file = next(Path(PIL.__file__).parent.glob("_imaging*"))
    python_dll = next(iter(Path(sys.base_prefix).glob("*.dll")), None) or Path(sys.executable)
    stray = tmp_path / "libmystery.so.1"
    stray.write_bytes(b"x")
    dists, natives = third_party.classify_bundled_binaries([
        (f"PIL/{pil_file.name}", str(pil_file)),
        (python_dll.name, str(python_dll)),
        ("libmystery.so.1", str(stray)),
    ])
    assert [d.metadata["Name"].lower() for d in dists] == ["pillow"]
    assert natives == [("libmystery.so.1", str(stray))]


def test_linux_host_library_policy():
    host = third_party.linux_host_library
    assert host("libglib-2.0.so.0", "/lib/x86_64-linux-gnu/libglib-2.0.so.0")
    assert host("libnss3.so", "/usr/lib/x86_64-linux-gnu/libnss3.so")
    assert not host("libxcb-cursor.so.0", "/lib/x86_64-linux-gnu/libxcb-cursor.so.0")
    assert not host("libQt6Core.so.6", "/opt/venv/lib/python3.12/site-packages/PySide6/Qt/lib/x")


def test_dual_license_choice_clears_gate():
    zstd = third_party.Component(
        "Zstandard (zstd 1.5.7_1)", "see license file",
        texts=[{"title": "COPYING", "text": "GNU GENERAL PUBLIC LICENSE\nVersion 2"}],
    )
    third_party.apply_license_choices([zstd])
    assert zstd.license == "BSD-3-Clause"
    assert third_party.copyleft_violations([zstd], "darwin") == []
