"""Inventory of third-party software shipped with Papirus, with license texts.

The build (``scripts/build.py``) writes the inventory for the exact platform
package being built; the app shows it under About → Open source licenses.
When running from source, the inventory is computed live from the installed
Python packages plus the curated native components below.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from importlib.metadata import PackageNotFoundError, distribution, distributions
from pathlib import Path

from . import __version__

LICENSE_DIR = Path(__file__).parent / "licenses"
BUNDLED_INVENTORY = Path(__file__).parent / "third_party" / "third_party.json"
APP_DIST = "papirus"
LICENSE_FILE_RE = re.compile(r"(licen[cs]e|copying|notice|authors|copyright)", re.I)


@dataclass
class Component:
    name: str
    license: str
    version: str = ""
    url: str = ""
    kind: str = "python"  # python | native
    files: list[str] = field(default_factory=list)  # bundled file names (native)
    note: str = ""
    texts: list[dict[str, str]] = field(default_factory=list)  # {"title", "text"}


class InventoryError(RuntimeError):
    pass


def spdx_text(identifier: str) -> dict[str, str]:
    """Reference to a standard license text; the text itself is stored once per inventory."""
    if not (LICENSE_DIR / f"{identifier}.txt").is_file():
        raise InventoryError(f"Missing standard license text: {identifier}")
    return {"title": f"{identifier} license text", "spdx": identifier}


def standard_text(identifier: str) -> str:
    return (LICENSE_DIR / f"{identifier}.txt").read_text(encoding="utf-8")


# ───────────── Python packages ─────────────

def _normal(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def python_closure(root: str = APP_DIST) -> list:
    """Installed distributions the app depends on (respecting markers and extras)."""
    from packaging.requirements import Requirement

    found: dict[str, object] = {}
    visited: set[tuple[str, tuple[str, ...]]] = set()

    def walk(name: str, extras: tuple[str, ...] = ()) -> None:
        key = (_normal(name), tuple(sorted(extras)))
        if key in visited:
            return
        visited.add(key)
        try:
            dist = distribution(name)
        except PackageNotFoundError:
            return
        found[_normal(name)] = dist
        for raw in dist.requires or []:
            requirement = Requirement(raw)
            if requirement.marker is not None and not any(
                requirement.marker.evaluate({"extra": extra}) for extra in (*extras, "")
            ):
                continue
            walk(requirement.name, tuple(requirement.extras))

    walk(root)
    found.pop(_normal(root), None)
    return [found[key] for key in sorted(found)]


# Packages whose wheels ship no license file: name pattern -> (license, standard texts).
# The copyright line is taken from the package's own Author metadata.
PYTHON_OVERRIDES: list[tuple[str, str, list[str]]] = [
    (r"^proxy-tools$", "MIT", ["MIT"]),
    # PyObjC (macOS) is MIT licensed.
    (r"^pyobjc(-core|-framework-.+)?$", "MIT", ["MIT"]),
    # Qt for Python (Linux): used under the LGPL-3.0 option, which requires the GPL-3.0 text.
    (r"^(pyside6(-.+)?|shiboken6(-.+)?)$", "LGPL-3.0-only", ["LGPL-3.0-only", "GPL-3.0-only"]),
]


def python_override(name: str) -> tuple[str, list[str]] | None:
    for pattern, license_name, spdx_ids in PYTHON_OVERRIDES:
        if re.match(pattern, _normal(name)):
            return license_name, spdx_ids
    return None


# License files a wheel ships for components that are not in the build we redistribute.
# pikepdf's GPL-3.0 text belongs to the GCC runtime libraries of its *musllinux* wheels
# (GPL-3.0 WITH GCC Runtime Library Exception); Windows, macOS and manylinux wheels contain
# no GPL code, and the app never ships musllinux wheels. Any GCC runtime library that does
# end up in a package is still inventoried (and allowed) by its file name below.
PYTHON_TEXT_EXCLUDES: dict[str, set[str]] = {
    "pikepdf": {"GPL-3.0.txt", "GCC-exception-3.1.txt"},
}

# Packages that ship a license file but no license field in their metadata.
LICENSE_NAMES = {"clr-loader": "MIT"}


def python_component(dist) -> Component:
    name = dist.metadata["Name"]
    license_name = (
        dist.metadata.get("License-Expression")
        or next(iter((dist.metadata.get("License") or "").splitlines()), "")
        or ", ".join(
            classifier.split("::")[-1].strip()
            for classifier in dist.metadata.get_all("Classifier") or []
            if classifier.startswith("License ::")
        )
    )
    urls = dist.metadata.get_all("Project-URL") or []
    labelled = {
        label.strip().lower(): link.strip()
        for label, _, link in (entry.partition(",") for entry in urls) if link
    }
    url = dist.metadata.get("Home-page") or next(
        (labelled[key] for key in ("homepage", "home", "source", "source code", "repository",
                                   "github", "documentation") if key in labelled),
        next(iter(labelled.values()), ""),
    )
    texts = []
    for file in dist.files or []:
        path = str(file)
        if ".dist-info" in path and (
            LICENSE_FILE_RE.search(Path(path).name) or "/licenses/" in path.replace("\\", "/")
        ):
            try:
                text = Path(dist.locate_file(file)).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            texts.append({"title": Path(path).name, "text": text})
    skipped = PYTHON_TEXT_EXCLUDES.get(_normal(name), set())
    texts = [text for text in texts if text["title"] not in skipped]
    license_name = license_name or LICENSE_NAMES.get(_normal(name), "")
    override = python_override(name)
    if not texts and override:
        license_name = license_name or override[0]
        author = dist.metadata.get("Author") or dist.metadata.get("Author-email") or ""
        if author:
            texts.append({"title": "Copyright", "text": f"Copyright (c) {author}"})
        texts.extend(spdx_text(identifier) for identifier in override[1])
    return Component(
        name=name,
        version=dist.version,
        license=license_name.strip()[:120] or "UNKNOWN",
        url=url,
        texts=texts,
    )


# ───────────── Native components ─────────────

def _native(name, license_name, url, spdx_ids, note=""):
    return {"name": name, "license": license_name, "url": url, "spdx": spdx_ids, "note": note}


# Copyleft libraries are rejected by the release gate; this note only appears in local
# (non-strict) builds that still contain one.
SOURCE_NOTE = (
    "Copyleft library: its corresponding source code must accompany any distribution. "
    "Release builds of Papirus do not include it."
)

# Library file name patterns → component. Used on Windows (and as a fallback elsewhere).
NATIVE_LIBRARIES: list[tuple[str, dict]] = [
    (r"^(lib)?tesseract", _native("Tesseract OCR", "Apache-2.0",
     "https://github.com/tesseract-ocr/tesseract", ["Apache-2.0"])),
    (r"^(lib)?lept", _native("Leptonica", "BSD-2-Clause",
     "http://www.leptonica.org/", ["BSD-2-Clause"])),
    (r"^lib[Ll]erc", _native("LERC", "Apache-2.0", "https://github.com/Esri/lerc", ["Apache-2.0"])),
    (r"^(lib)?qpdf", _native("QPDF", "Apache-2.0", "https://github.com/qpdf/qpdf",
     ["Apache-2.0"], "Bundled by pikepdf; the Windows build statically links OpenSSL "
     "(Apache-2.0) and zlib (Zlib).")),
    (r"^libarchive", _native("libarchive", "BSD-2-Clause",
     "https://www.libarchive.org/", ["BSD-2-Clause"])),
    (r"^libb2", _native("libb2 (BLAKE2)", "CC0-1.0", "https://github.com/BLAKE2/libb2",
     ["CC0-1.0"])),
    (r"^libbrotli", _native("Brotli", "MIT", "https://github.com/google/brotli", ["MIT"])),
    (r"^libbz2", _native("bzip2", "bzip2-1.0.6", "https://sourceware.org/bzip2/",
     ["bzip2-1.0.6"])),
    (r"^libcurl", _native("curl", "curl", "https://curl.se/", ["curl"])),
    (r"^libdeflate", _native("libdeflate", "MIT", "https://github.com/ebiggers/libdeflate",
     ["MIT"])),
    (r"^libexpat", _native("Expat", "MIT", "https://libexpat.github.io/", ["MIT"])),
    (r"^lib(gcc_s|stdc\+\+|gomp|atomic)", _native(
        "GCC runtime libraries", "GPL-3.0-or-later WITH GCC-exception-3.1",
        "https://gcc.gnu.org/", ["GPL-3.0-only", "GCC-exception-3.1"],
        "Covered by the GCC Runtime Library Exception.")),
    (r"^libgif", _native("GIFLIB", "MIT", "https://giflib.sourceforge.net/", ["MIT"])),
    (r"^lib(iconv|charset)", _native("GNU libiconv", "LGPL-2.1-or-later",
     "https://www.gnu.org/software/libiconv/", ["LGPL-2.1-only"], SOURCE_NOTE)),
    (r"^libidn2", _native("GNU Libidn2", "LGPL-3.0-or-later",
     "https://www.gnu.org/software/libidn/", ["LGPL-3.0-only", "GPL-3.0-only"], SOURCE_NOTE)),
    (r"^libintl", _native("GNU gettext runtime (libintl)", "LGPL-2.1-or-later",
     "https://www.gnu.org/software/gettext/", ["LGPL-2.1-only"], SOURCE_NOTE)),
    (r"^libjbig", _native("JBIG-KIT", "GPL-2.0-or-later",
     "https://www.cl.cam.ac.uk/~mgk25/jbigkit/", ["GPL-2.0-only"], SOURCE_NOTE)),
    (r"^(lib)?(turbo)?jpeg", _native("libjpeg-turbo", "IJG AND BSD-3-Clause AND Zlib",
     "https://libjpeg-turbo.org/", ["IJG", "BSD-3-Clause", "Zlib"])),
    (r"^liblz4", _native("LZ4", "BSD-2-Clause", "https://lz4.org/", ["BSD-2-Clause"])),
    (r"^liblzma", _native("XZ Utils (liblzma)", "0BSD", "https://tukaani.org/xz/", ["0BSD"])),
    (r"^libopenjp2", _native("OpenJPEG", "BSD-2-Clause", "https://www.openjpeg.org/",
     ["BSD-2-Clause"])),
    (r"^libpng", _native("libpng", "libpng-2.0", "http://www.libpng.org/", ["libpng-2.0"])),
    (r"^libpsl", _native("libpsl", "MIT", "https://github.com/rockdaboot/libpsl", ["MIT"])),
    (r"^lib(webp|sharpyuv)", _native("libwebp", "BSD-3-Clause",
     "https://chromium.googlesource.com/webm/libwebp", ["BSD-3-Clause"])),
    (r"^libssh2", _native("libssh2", "BSD-3-Clause", "https://libssh2.org/", ["BSD-3-Clause"])),
    (r"^libtiff", _native("LibTIFF", "libtiff", "https://libtiff.gitlab.io/libtiff/", ["libtiff"])),
    (r"^libunistring", _native("GNU libunistring", "LGPL-3.0-or-later",
     "https://www.gnu.org/software/libunistring/", ["LGPL-3.0-only", "GPL-3.0-only"],
     SOURCE_NOTE)),
    (r"^libwinpthread", _native("MinGW-w64 winpthreads", "MIT AND BSD-3-Clause",
     "https://www.mingw-w64.org/", ["MIT", "BSD-3-Clause"])),
    (r"^libzstd", _native("Zstandard", "BSD-3-Clause", "https://facebook.github.io/zstd/",
     ["BSD-3-Clause"])),
    (r"^(zlib|libz\.)", _native("zlib", "Zlib", "https://zlib.net/", ["Zlib"])),
    (r"^lib(ssl|crypto)", _native("OpenSSL", "Apache-2.0", "https://www.openssl.org/",
     ["Apache-2.0"])),
    (r"^(lib)?icu", _native("ICU", "Unicode-3.0", "https://icu.unicode.org/", ["Unicode-3.0"])),
    (r"^libffi", _native("libffi", "MIT", "https://sourceware.org/libffi/", ["MIT"])),
    (r"^(vcruntime|msvcp|concrt|ucrtbase|api-ms-win-)", _native(
        "Microsoft Visual C++ Runtime / Universal CRT", "LicenseRef-Microsoft-Redistributable",
        "https://learn.microsoft.com/cpp/windows/redistributing-visual-cpp-files", [],
        "Redistributed under the Microsoft Visual C++ Redistributable license terms.")),
    (r"^libxml2", _native("libxml2", "MIT", "https://gitlab.gnome.org/GNOME/libxml2", ["MIT"])),
]


def match_library(file_name: str) -> dict | None:
    for pattern, info in NATIVE_LIBRARIES:
        if re.search(pattern, file_name, re.I):
            return info
    return None


def _component_from(info: dict, files: list[str] | None = None) -> Component:
    return Component(
        name=info["name"],
        license=info["license"],
        url=info["url"],
        kind="native",
        files=sorted(files or []),
        note=info.get("note", ""),
        texts=[spdx_text(identifier) for identifier in info["spdx"]],
    )


def python_runtime() -> Component:
    candidates = [
        Path(sys.base_prefix) / "LICENSE.txt",
        Path(sys.base_prefix) / "lib" / f"python{sys.version_info[0]}.{sys.version_info[1]}"
        / "LICENSE.txt",
    ]
    for path in candidates:
        if path.is_file():
            text = path.read_text(encoding="utf-8", errors="replace")
            return Component(
                "Python", "PSF-2.0", f"{sys.version_info[0]}.{sys.version_info[1]}."
                f"{sys.version_info[2]}", "https://www.python.org/", "native",
                note="Includes the licenses of libraries bundled with Python "
                     "(OpenSSL, libffi, zlib, expat, …).",
                texts=[{"title": "Python LICENSE", "text": text}],
            )
    return Component("Python", "PSF-2.0", sys.version.split()[0], "https://www.python.org/",
                     "native", texts=[spdx_text("PSF-2.0")])


def platform_components(target: str = sys.platform) -> list[Component]:
    """Native pieces that are always part of a package on the given platform."""
    components = [python_runtime()]
    try:
        installer = distribution("pyinstaller")
        texts = [
            {"title": Path(str(file)).name,
             "text": Path(installer.locate_file(file)).read_text(encoding="utf-8")}
            for file in installer.files or []
            if ".dist-info" in str(file) and LICENSE_FILE_RE.search(Path(str(file)).name)
        ]
        components.append(Component(
            "PyInstaller bootloader", "GPL-2.0-or-later WITH Bootloader-exception",
            installer.version, "https://pyinstaller.org/", "native",
            note="The bootloader exception allows distributing the bundled app under any license.",
            texts=texts,
        ))
    except PackageNotFoundError:
        pass
    if target == "win32":
        components.append(Component(
            "Microsoft Edge WebView2 SDK (loader and .NET interop)", "BSD-3-Clause",
            url="https://developer.microsoft.com/microsoft-edge/webview2/", kind="native",
            note="Copyright (C) Microsoft Corporation. The WebView2 runtime itself is part "
                 "of Windows and is not distributed with this app.",
            texts=[spdx_text("BSD-3-Clause")],
        ))
    if target.startswith("linux"):
        components.append(qt_component())
    return components


# One GitHub release per Qt version holds the mirrored Qt / PySide6 source archives
# (created by the release workflow); every Linux package links to it.
QT_SOURCE_RELEASE = "https://github.com/NidusByte-Tech/papirus/releases/tag/qt-source-{version}"


def qt_component() -> Component:
    """Qt as shipped inside PySide6, with links to the exact-version source code."""
    try:
        version = distribution("PySide6").version
    except PackageNotFoundError:
        version = ""
    if version:
        major_minor = ".".join(version.split(".")[:2])
        sources = (
            f"Complete corresponding source code for Qt {version} and Qt for Python "
            f"{version}, mirrored by this project: {QT_SOURCE_RELEASE.format(version=version)} "
            f"(official: https://download.qt.io/official_releases/qt/{major_minor}/{version}"
            f"/single/ and https://download.qt.io/official_releases/QtForPython/pyside6/"
            f"PySide6-{version}-src/)"
        )
    else:
        sources = "Source code: https://download.qt.io/official_releases/qt/"
    return Component(
        "Qt 6 (including Qt WebEngine / Chromium)", "LGPL-3.0-only", version,
        url="https://www.qt.io/", kind="native",
        note="Used through Qt for Python (PySide6) as separate, unmodified shared libraries "
             "that you may replace with your own builds (extract the AppImage with "
             "--appimage-extract). " + sources + ". Chromium third-party notices are "
             "included in the Qt WebEngine resources.",
        texts=[spdx_text("LGPL-3.0-only"), spdx_text("GPL-3.0-only")],
    )


# ───────────── Inventory ─────────────

def native_library_components(
    library_files: list[str],
    license_files: dict[str, dict] | None = None,
) -> tuple[list[Component], list[str]]:
    """Group bundled native libraries into components.

    ``license_files`` maps a library file name to a component found by the
    build from the system package manager ({"name", "license", "url", "texts"}).
    Returns (components, unknown file names).
    """
    grouped: dict[str, Component] = {}
    unknown: list[str] = []
    for file_name in sorted(set(library_files)):
        known = (license_files or {}).get(file_name)
        if known:
            component = grouped.setdefault(known["name"], Component(
                name=known["name"], license=known.get("license", ""), url=known.get("url", ""),
                kind="native", note=known.get("note", ""), texts=known["texts"],
            ))
            component.files.append(file_name)
            continue
        info = match_library(file_name)
        if info is None:
            unknown.append(file_name)
            continue
        component = grouped.setdefault(info["name"], _component_from(info))
        component.files.append(file_name)
    for component in grouped.values():
        component.files.sort()
    return sorted(grouped.values(), key=lambda item: item.name.lower()), unknown


# Copyleft components allowed in a package. Everything else under GPL/LGPL fails a
# strict (release) build, so the Windows and macOS packages stay free of them and
# no third-party source archive has to be published.
COPYLEFT_ALLOWED = {
    # papirus-native is Papirus' own Rust module, under Papirus' own license (GPL-3.0).
    "all": [r"^PyInstaller bootloader", r"^GCC runtime libraries", r"^papirus[-_]native$"],
    "linux": [r"^Qt 6 ", r"^PySide6", r"^shiboken6", r"^libstdc\+\+6", r"^libgcc-s1"],
}
# On Linux, system libraries are identified by their Ubuntu package; only these may ship.
LINUX_SYSTEM_PACKAGES = [
    r"^libstdc\+\+6\b", r"^libgcc-s1\b",
    # MIT-licensed X11 helpers that Qt needs and many desktops do not install by default.
    r"^libxcb-(cursor0|icccm4|image0|keysyms1|render-util0|util1)\b", r"^libxkbcommon-x11-0\b",
]

# Linux: system libraries that stay in the package. Everything else that PyInstaller
# finds in the system library folders is provided by the user's desktop (as in other
# AppImages) and is not redistributed.
LINUX_BUNDLED_SYSTEM_LIBS = re.compile(
    r"^lib(xcb-(cursor|icccm|image|keysyms|render-util|util)|xkbcommon-x11|stdc\+\+|gcc_s)\.so"
)
LINUX_SYSTEM_DIRS = ("/lib/", "/lib64/", "/usr/lib/", "/usr/lib64/")


def linux_host_library(name: str, source: str) -> bool:
    """True for a system library the Linux package should load from the user's desktop."""
    return source.startswith(LINUX_SYSTEM_DIRS) and not LINUX_BUNDLED_SYSTEM_LIBS.match(name)


COPYLEFT_HEADER_RE = re.compile(
    r"GNU (LESSER |LIBRARY |AFFERO )?GENERAL PUBLIC LICENSE", re.I
)
# Components whose license files include a GPL text only as one option of a dual license,
# with the permissive option chosen: name pattern -> the option we use.
DUAL_LICENSE_CHOICES: dict[str, tuple[str, str]] = {
    r"\(xz \d": ("0BSD", "liblzma is licensed 0BSD. The GPL/LGPL texts installed with the "
                          "xz package cover its command-line scripts, which are not shipped."),
    r"\(zstd \d": ("BSD-3-Clause", "Zstandard is dual-licensed BSD-3-Clause OR GPL-2.0-only; "
                                    "it is used here under BSD-3-Clause."),
}


def apply_license_choices(components: list[Component]) -> None:
    for component in components:
        for pattern, (choice, note) in DUAL_LICENSE_CHOICES.items():
            if re.search(pattern, component.name):
                component.license = choice
                component.note = " ".join(filter(None, [component.note, note]))


GCC_EXCEPTION_RE = re.compile(r"GCC RUNTIME LIBRARY EXCEPTION", re.I)
# libquadmath is LGPL-2.1 *without* the runtime exception (bundled by NumPy 2.3/2.4 wheels for
# Linux and macOS, not by 2.5+): never classified with the GCC runtime, always reported.
QUADMATH_RE = re.compile(r"^Name:\s*libquadmath\b", re.I | re.M)


def copyleft_text(component: Component) -> bool:
    """True if one of the component's own license texts is a GNU (L)GPL text.

    Texts that carry the GCC Runtime Library Exception (libgcc / libstdc++) are
    exempt: the exception removes the source-code obligation for programs using them.
    """
    for text in component.texts:
        body = text.get("text", "")
        if QUADMATH_RE.search(body):
            return True
        head = body[:600]
        if COPYLEFT_HEADER_RE.search(head) and not GCC_EXCEPTION_RE.search(head):
            return True
    return False


def copyleft_violations(components: list[Component], target: str = sys.platform) -> list[str]:
    allowed = COPYLEFT_ALLOWED["all"] + (
        COPYLEFT_ALLOWED["linux"] if target.startswith("linux") else []
    )
    problems = []
    for component in components:
        if any(re.search(pattern, component.name) for pattern in allowed):
            continue
        if any(re.search(pattern, component.name) for pattern in DUAL_LICENSE_CHOICES):
            continue
        if "GPL" in component.license.upper():
            problems.append(f"{component.name} ({component.license})")
        elif copyleft_text(component):
            problems.append(f"{component.name} (license text is a GNU GPL/LGPL)")
        elif (
            target.startswith("linux")
            and "Debian/Ubuntu package" in component.note
            and not any(re.search(pattern, component.name) for pattern in LINUX_SYSTEM_PACKAGES)
        ):
            problems.append(f"{component.name} (unexpected system library)")
    return problems


def vcpkg_components(installed_dir: Path) -> list[Component]:
    """Components built from source with vcpkg, with their copyright files and versions."""
    components = []
    share = Path(installed_dir) / "share"
    for port_dir in sorted(share.iterdir()) if share.is_dir() else []:
        copyright_file = port_dir / "copyright"
        if port_dir.name.startswith("vcpkg-") or not copyright_file.is_file():
            continue
        version, license_name = "", ""
        spdx_file = port_dir / "vcpkg.spdx.json"
        if spdx_file.is_file():
            try:
                package = json.loads(spdx_file.read_text(encoding="utf-8"))["packages"][0]
                version = package.get("versionInfo", "")
                for key in ("licenseConcluded", "licenseDeclared"):
                    value = package.get(key, "")
                    if value and value != "NOASSERTION":
                        license_name = value
                        break
            except (KeyError, IndexError, ValueError):
                pass
        info = match_library(port_dir.name) or match_library(f"lib{port_dir.name}")
        components.append(Component(
            name=f"{info['name'] if info else port_dir.name} ({port_dir.name})",
            license=license_name or (info["license"] if info else "see copyright file"),
            version=version.split("#")[0],
            url=info["url"] if info else f"https://vcpkg.io/en/package/{port_dir.name}",
            kind="native",
            note="Built from source with vcpkg and linked into the bundled tesseract program.",
            texts=[{"title": "copyright",
                    "text": copyright_file.read_text(encoding="utf-8", errors="replace")}],
        ))
    return components


def _path_key(path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def classify_bundled_binaries(
    binaries: list[tuple[str, str]],
) -> tuple[list, list[tuple[str, str]]]:
    """Sort every native file PyInstaller bundled by where it came from.

    Returns (Python distributions that own some of the files, other native files as
    (file name, source path)). Files from the Python installation itself are covered
    by the "Python" component and are not returned.
    """
    owners: dict[str, object] = {}
    for dist in distributions():
        for file in dist.files or []:
            owners[_path_key(dist.locate_file(file))] = dist
    python_roots = {_path_key(Path(root).resolve()) for root in (sys.base_prefix, sys.prefix)}
    dists: dict[str, object] = {}
    natives: list[tuple[str, str]] = []
    for destination, source in binaries:
        key = _path_key(source)
        resolved = _path_key(Path(source).resolve())
        owner = owners.get(key) or owners.get(resolved)
        info = match_library(Path(destination).name)
        if owner is not None:
            dists[_normal(owner.metadata["Name"])] = owner
        elif info and info["name"].startswith("Microsoft Visual C++"):
            # Shipped inside the Python folder, but licensed by Microsoft: list it separately.
            natives.append((Path(destination).name, source))
        elif any(resolved.startswith(root + os.sep) for root in python_roots):
            continue
        else:
            natives.append((Path(destination).name, source))
    return list(dists.values()), natives


FONTS = [
    ("Inter", "https://github.com/rsms/inter",
     ["Inter_400Regular.woff2", "Inter_700Bold.woff2"]),
    ("Manrope", "https://github.com/googlefonts/manrope", ["Manrope_700Bold.woff2"]),
]


def bundled_data_components() -> list[Component]:
    """Data files (not code) shipped inside the package: the sRGB profile of PDF/A output
    and the interface fonts."""
    components = []
    path = LICENSE_DIR / "ICC-sRGB2014.txt"
    if path.is_file():
        components.append(Component(
            name="sRGB2014 ICC color profile", license="ICC free-distribution license",
            url="https://registry.color.org/rgb-registry/srgbprofiles", kind="native",
            files=["sRGB2014.icc"],
            note="Embedded unmodified as the output intent of PDF/A files.",
            texts=[{"title": "ICC license", "text": path.read_text(encoding="utf-8")}],
        ))
    for family, url, files in FONTS:
        path = LICENSE_DIR / f"OFL-1.1-{family}.txt"
        if path.is_file():
            components.append(Component(
                name=f"{family} font", license="OFL-1.1", url=url, kind="native", files=files,
                note="Interface font, converted from TTF to WOFF2 without other changes.",
                texts=[{"title": "SIL Open Font License 1.1",
                        "text": path.read_text(encoding="utf-8")}],
            ))
    return components


def build_inventory(
    library_files: list[str] | None = None,
    license_files: dict[str, dict] | None = None,
    strict: bool = False,
    extra_components: list[Component] | None = None,
    bundled_dists: list | None = None,
) -> dict:
    closure = python_closure()
    known = {_normal(dist.metadata["Name"]) for dist in closure}
    # Packages PyInstaller bundled although they are not declared dependencies.
    closure += [
        dist for dist in bundled_dists or []
        if _normal(dist.metadata["Name"]) not in known
        and _normal(dist.metadata["Name"]) not in {_normal(APP_DIST), "pyinstaller"}
    ]
    python = [python_component(dist) for dist in closure]
    natives, unknown = native_library_components(library_files or [], license_files)
    natives = sorted(
        natives + list(extra_components or []) + bundled_data_components(),
        key=lambda item: item.name.lower(),
    )
    apply_license_choices(natives)
    missing = [item.name for item in python if not item.texts]
    if strict:
        violations = copyleft_violations(platform_components() + natives + python)
        if violations:
            raise InventoryError(
                "GPL/LGPL components are not allowed in this package (their source code would "
                "have to be published):\n" + "".join(f"  {item}\n" for item in violations)
            )
    if strict and (unknown or missing):
        raise InventoryError(
            "Unlicensed third-party components:\n"
            + "".join(f"  native library: {name}\n" for name in unknown)
            + "".join(f"  python package: {name}\n" for name in missing)
            + "Add them to NATIVE_LIBRARIES / PYTHON_OVERRIDES in papirus/third_party.py."
        )
    components = [asdict(component) for component in platform_components() + natives + python]
    used = sorted({
        text["spdx"] for component in components for text in component["texts"] if "spdx" in text
    })
    return {
        "app": {"name": "Papirus", "version": __version__, "license": "GPL-3.0-only"},
        "platform": sys.platform,
        "components": components,
        "standard_texts": {identifier: standard_text(identifier) for identifier in used},
    }


def copyleft_summary(inventory: dict) -> list[str]:
    """One accurate paragraph about GPL/LGPL components in this particular package."""
    lgpl = [
        component["name"] for component in inventory["components"]
        if "LGPL" in component["license"].upper()
    ]
    if not lgpl:
        return [
            "This package contains no components licensed under the GNU GPL or LGPL that",
            "require their source code to be provided. (The GCC runtime libraries and the",
            "PyInstaller bootloader are covered by their respective license exceptions.)",
        ]
    return [
        "Components licensed under the GNU LGPL: " + ", ".join(lgpl) + ".",
        "They are shipped unmodified as separate shared libraries that you may replace.",
        "Their complete corresponding source code is mirrored on this project's GitHub",
        "Releases; the exact link is in each component's entry below.",
    ]


def notices_text(inventory: dict) -> str:
    """Plain-text THIRD_PARTY_NOTICES for the package."""
    app = inventory["app"]
    lines = [
        f"{app['name']} {app['version']} — third-party software notices ({inventory['platform']})",
        "=" * 78,
        "",
        f"{app['name']} is licensed under the GNU General Public License v3.0. It includes the",
        "following third-party software, each under its own license as reproduced below.",
        "",
        *copyleft_summary(inventory),
        "",
    ]
    for component in inventory["components"]:
        version = f" {component['version']}" if component["version"] else ""
        lines.append(f"- {component['name']}{version} — {component['license']}")
    for component in inventory["components"]:
        version = f" {component['version']}" if component["version"] else ""
        lines += ["", "", "#" * 78, f"# {component['name']}{version}", "#" * 78, ""]
        lines.append(f"License: {component['license']}")
        if component["url"]:
            lines.append(f"Homepage: {component['url']}")
        if component["files"]:
            lines.append("Files: " + ", ".join(component["files"]))
        if component["note"]:
            lines.append(component["note"])
        for text in component["texts"]:
            if "spdx" in text:
                lines.append(f"License text: see “{text['spdx']}” in the appendix below.")
            else:
                lines += ["", f"--- {text['title']} ---", text["text"].rstrip()]
    lines += ["", "", "=" * 78, "Appendix: standard license texts", "=" * 78]
    for identifier, text in inventory.get("standard_texts", {}).items():
        lines += ["", "", "#" * 78, f"# {identifier}", "#" * 78, "", text.rstrip()]
    return "\n".join(lines) + "\n"


def write_inventory(output_dir: Path, inventory: dict) -> tuple[Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "third_party.json"
    text_path = output_dir / "THIRD_PARTY_NOTICES.txt"
    json_path.write_text(json.dumps(inventory, ensure_ascii=False), encoding="utf-8")
    text_path.write_text(notices_text(inventory), encoding="utf-8")
    return json_path, text_path


def load_inventory() -> dict:
    """The inventory written at build time, or a live one when running from source."""
    if BUNDLED_INVENTORY.is_file():
        return json.loads(BUNDLED_INVENTORY.read_text(encoding="utf-8"))
    return build_inventory()


# ───────────── System package lookups used by the build ─────────────

def debian_copyright(library_path: str) -> dict | None:
    """Find the Debian/Ubuntu package that owns a library and read its copyright file."""
    owner = ""
    candidates = [str(library_path), str(Path(library_path).resolve())]
    candidates += [path.replace("/usr/lib/", "/lib/", 1) for path in candidates]
    for candidate in dict.fromkeys(candidates):
        try:
            owner = subprocess.run(
                ["dpkg", "-S", candidate], capture_output=True, text=True, check=False,
            ).stdout
        except OSError:
            return None
        if owner:
            break
    match = re.match(r"([^:\s]+)", owner or "")
    if not match:
        return None
    package = match.group(1)
    copyright_file = Path("/usr/share/doc") / package / "copyright"
    if not copyright_file.is_file():
        return None
    version = subprocess.run(
        ["dpkg-query", "-W", "-f=${Version}", package], capture_output=True, text=True,
        check=False,
    ).stdout.strip()
    return {
        "name": f"{package} {version}".strip(),
        "license": "see copyright file",
        "url": f"https://packages.ubuntu.com/search?keywords={package}",
        "note": f"Debian/Ubuntu package {package}; source: apt-get source {package}.",
        "texts": [{"title": "copyright",
                   "text": copyright_file.read_text(encoding="utf-8", errors="replace")}],
    }


def homebrew_license(library_path: str) -> dict | None:
    """Read license files from the Homebrew keg that provided a dylib."""
    match = re.search(r"/Cellar/([^/]+)/([^/]+)/", str(Path(library_path).resolve()))
    if not match:
        return None
    keg = Path(str(Path(library_path).resolve())[: match.end()])
    texts = [
        {"title": path.name, "text": path.read_text(encoding="utf-8", errors="replace")}
        for path in sorted(keg.iterdir())
        if path.is_file() and LICENSE_FILE_RE.search(path.name)
    ]
    formula, version = match.group(1), match.group(2)
    info = match_library(Path(library_path).name)
    if not texts and info:
        texts = [spdx_text(identifier) for identifier in info["spdx"]]
    if not texts:
        return None
    return {
        "name": f"{info['name'] if info else formula} ({formula} {version})",
        "license": info["license"] if info else "see license file",
        "url": info["url"] if info else f"https://formulae.brew.sh/formula/{formula}",
        "note": info.get("note", "") if info else "",
        "texts": texts,
    }
