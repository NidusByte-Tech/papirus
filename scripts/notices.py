"""Generate the third-party notices from what PyInstaller actually bundles.

Called from ``pavrelio.spec`` right after the PyInstaller analysis, so every
native file that ends up in the package — including system libraries pulled in
by dependency analysis — is mapped to a component and its license. Release (CI)
builds fail on unknown, unlicensed or copyleft components.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
META = BUILD / "tesseract-meta.json"  # written by scripts/build.py prepare_tesseract()
OUTPUT = BUILD / "third_party"

sys.path.insert(0, str(ROOT / "src"))
from pavrelio import third_party  # noqa: E402


def _lookup(source: str) -> dict | None:
    if sys.platform.startswith("linux"):
        return third_party.debian_copyright(source)
    if sys.platform == "darwin":
        return third_party.homebrew_license(source)
    return None


def generate(bundled_binaries: list[tuple[str, str]]) -> list[Path]:
    meta = json.loads(META.read_text(encoding="utf-8")) if META.is_file() else {}

    # 1. The OCR engine folder (kept as data files, so PyInstaller does not analyse it).
    tesseract_dir = BUILD / "tesseract"
    covered = set(meta.get("covered_files", []))
    library_files = [
        path.name for path in tesseract_dir.rglob("*")
        if path.is_file() and "tessdata" not in path.parts and path.name not in covered
    ] if tesseract_dir.is_dir() else []
    license_files: dict[str, dict] = {}
    for name, source in meta.get("library_sources", {}).items():
        found = _lookup(source)
        if found:
            license_files[name] = found

    extra = []
    if meta.get("vcpkg_dir"):
        extra = third_party.vcpkg_components(Path(meta["vcpkg_dir"]))

    # 2. Everything PyInstaller collected as a binary.
    bundled_dists, natives = third_party.classify_bundled_binaries(bundled_binaries)
    for name, source in natives:
        library_files.append(name)
        found = _lookup(source)
        if found:
            license_files.setdefault(name, found)

    inventory = third_party.build_inventory(
        library_files,
        license_files,
        strict=bool(os.environ.get("CI", "").strip()),
        extra_components=extra,
        bundled_dists=bundled_dists,
    )
    if OUTPUT.exists():
        for old in OUTPUT.iterdir():
            old.unlink()
    json_path, text_path = third_party.write_inventory(OUTPUT, inventory)
    report = OUTPUT / "bundled-binaries.txt"  # audit trail: every native file and its source
    report.write_text(
        "".join(f"{name}\t{source}\n" for name, source in sorted(bundled_binaries)),
        encoding="utf-8",
    )
    print(
        f"Third-party notices: {len(inventory['components'])} components, "
        f"{len(bundled_binaries)} bundled binaries checked -> {text_path}"
    )
    return [json_path, text_path]
