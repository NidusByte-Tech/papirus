"""Write NOTICE: the licences of the Rust crates linked into the pavrelio_native module.

Only crates that end up in the binary are listed (``cargo tree -e normal,no-proc-macro``:
proc-macro crates and their dependencies run at build time only). Dual-licensed
``MIT OR Apache-2.0`` crates are used under MIT. The file ships in the wheel's ``.dist-info``
(``license-files``), where Pavrelio's licence inventory picks it up. ``--check`` fails when
NOTICE is out of date (run in CI).

    python native/notice.py [--check]
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
NOTICE = HERE / "NOTICE"
CHOICE = {"MIT OR Apache-2.0": "MIT", "Apache-2.0 OR MIT": "MIT"}
FILES = {"MIT": ("LICENSE-MIT", "LICENSE"), "Apache-2.0": ("LICENSE-APACHE", "LICENSE")}


def cargo(*args: str) -> str:
    return subprocess.run(
        ["cargo", *args], cwd=HERE, check=True, capture_output=True, text=True
    ).stdout


def linked_crates() -> set[tuple[str, str]]:
    tree = cargo(
        "tree", "-e", "normal,no-proc-macro", "--prefix", "none", "--format", "{p} {f}"
    )
    crates = set()
    for line in tree.splitlines():
        parts = line.split()
        if len(parts) >= 2 and "(proc-macro)" not in line and parts[0] != "pavrelio-native":
            crates.add((parts[0], parts[1].lstrip("v")))
    return crates


def render() -> str:
    metadata = json.loads(cargo("metadata", "--format-version", "1"))
    wanted = linked_crates()
    sections = [
        "Third-party Rust crates linked into pavrelio_native\n"
        "====================================================\n"
    ]
    for package in sorted(metadata["packages"], key=lambda item: item["name"]):
        if (package["name"], package["version"]) not in wanted:
            continue
        declared = package.get("license") or ""
        used = CHOICE.get(declared, declared)
        if used not in FILES:
            raise SystemExit(f"{package['name']}: unexpected licence {declared!r}")
        folder = Path(package["manifest_path"]).parent
        text = next(
            (folder / name).read_text(encoding="utf-8")
            for name in FILES[used] if (folder / name).is_file()
        )
        note = f" (used under {used})" if used != declared else ""
        sections.append(
            f"\n{package['name']} {package['version']}\n"
            f"License: {declared}{note}\n"
            f"Source: {package.get('repository') or ''}\n\n{text.strip()}\n"
        )
    return "\n".join(sections)


def main() -> None:
    content = render()
    if "--check" in sys.argv:
        if not NOTICE.is_file() or NOTICE.read_text(encoding="utf-8") != content:
            raise SystemExit("native/NOTICE is out of date: run python native/notice.py")
        return
    NOTICE.write_text(content, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
