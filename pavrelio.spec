# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller recipe for the Pavrelio desktop app.

Produces a windowed, one-folder build on every platform:
  Windows  dist/Pavrelio/Pavrelio.exe   (packaged by Inno Setup)
  macOS    dist/Pavrelio.app               (packaged into a .dmg)
  Linux    dist/pavrelio/pavrelio       (packaged into an AppImage)
"""

import platform
import re
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

PROJECT_ROOT = Path(SPECPATH)
SOURCE = PROJECT_ROOT / "src" / "pavrelio"
ASSETS = PROJECT_ROOT / "assets"
VERSION = re.search(
    r'__version__\s*=\s*"([^"]+)"', (SOURCE / "__init__.py").read_text(encoding="utf-8")
).group(1)

IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"
APP_NAME = "Pavrelio"
EXE_NAME = APP_NAME if (IS_WIN or IS_MAC) else "pavrelio"
BUNDLE_ID = "io.github.berksemerci.pavrelio"

datas = [
    (str(SOURCE / "static"), "pavrelio/static"),
    (str(SOURCE / "licenses"), "pavrelio/licenses"),
    (str(SOURCE / "data"), "pavrelio/data"),  # sRGB ICC profile for PDF/A (ICC license)
    (str(PROJECT_ROOT / "LICENSE"), "pavrelio"),
]
datas += collect_data_files("webview")
binaries = []
hiddenimports = collect_submodules("uvicorn") + collect_submodules(
    "webview.platforms", filter=lambda name: name.rsplit(".", 1)[-1] not in {"android", "cef"}
)

# Worker-pool task module is imported by name in child processes; XMP support needs lxml.
# redact_search is also the target of a one-shot spawned process (user regular expressions).
hiddenimports += ["pavrelio.parallel_tasks", "pavrelio.workers", "pavrelio.redact_search", "lxml.etree"]
# Scan clean-up page tasks run in worker processes (NumPy is collected by its PyInstaller hook).
hiddenimports += ["pavrelio.scan_tasks", "pavrelio.scan_engine", "numpy"]
# PDF comparison and PDF -> PowerPoint page tasks also run in worker processes (python-pptx's
# default template is a data file collected with the package below).
hiddenimports += ["pavrelio.compare_tasks", "pavrelio.pptx_tasks", "pavrelio.text_tasks"]
hiddenimports += ["pavrelio_native"]  # Rust word diff (#41); optional, see native/README.md

for package in (
    "pypdfium2", "pypdfium2_raw", "docx", "pptx", "multipart", "python_multipart", "reportlab",
    "pdfminer",  # CMap data for CID fonts (redaction reads fonts through pdfminer)
    "pikepdf",  # compiled _core module + the QPDF shared library in pikepdf.libs / .dylibs
):
    try:
        package_datas, package_binaries, package_imports = collect_all(package)
    except Exception:  # package not installed on this platform/version
        continue
    datas += package_datas
    binaries += package_binaries
    hiddenimports += package_imports

# Digital signatures (pyHanko + validator): the Mozilla root bundle (certifi's cacert.pem) and the
# time-zone data (tzlocal) are data files; aiohttp (the optional RFC 3161 client) and its compiled
# helpers are collected whole. The pyHanko extras that are not installed (PKCS#11, OpenType
# fonts, EU qualified-trust lists, the CLI) are left out on purpose.
for package in ("pyhanko_certvalidator", "certifi", "tzdata", "aiohttp", "multidict", "yarl",
                "frozenlist", "propcache", "aiosignal", "asn1crypto"):
    try:
        package_datas, package_binaries, package_imports = collect_all(package)
    except Exception:  # not installed on this platform/version
        continue
    datas += package_datas
    binaries += package_binaries
    hiddenimports += package_imports
datas += collect_data_files("pyhanko")
hiddenimports += collect_submodules(
    "pyhanko",
    filter=lambda name: not any(part in name for part in ("pkcs11", "opentype", "qualified", "cli")),
)

# Optional Tesseract OCR engine prepared by scripts/build.py (Windows builds).
TESSERACT_BUNDLE = PROJECT_ROOT / "build" / "tesseract"
if (TESSERACT_BUNDLE / "tessdata").is_dir():
    for path in TESSERACT_BUNDLE.rglob("*"):
        if path.is_file():
            target = Path("tesseract") / path.relative_to(TESSERACT_BUNDLE).parent
            datas.append((str(path), str(target)))

# Only bundle the webview backend that the current platform actually uses.
excludes = ["pytest", "ruff", "tkinter", "PyQt5", "PyQt6", "PySide2", "gi"]
if not sys.platform.startswith("linux"):
    excludes += ["PySide6", "qtpy"]

a = Analysis(
    [str(PROJECT_ROOT / "scripts" / "launcher.py")],
    pathex=[str(PROJECT_ROOT / "src")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=1,
)

# License inventory of exactly what is bundled (About -> Open source licenses).
sys.path.insert(0, str(PROJECT_ROOT / "scripts"))
import notices  # noqa: E402

if sys.platform.startswith("linux"):
    # Load desktop system libraries (GLib, GTK, X11, fontconfig, NSS, ...) from the user's
    # system instead of redistributing them; keep only the few Qt needs that are often missing.
    from pavrelio.third_party import linux_host_library

    kept = [entry for entry in a.binaries if not linux_host_library(Path(entry[0]).name, entry[1])]
    print(f"Linux: {len(a.binaries) - len(kept)} system libraries left to the host system")
    a.binaries = kept

for generated in notices.generate([(dest, src) for dest, src, _kind in a.binaries]):
    a.datas.append((f"pavrelio/third_party/{generated.name}", str(generated), "DATA"))

pyz = PYZ(a.pure)

if IS_WIN:
    icon = str(ASSETS / "app-icon.ico")
elif IS_MAC:
    icon = str(ASSETS / "app-icon.icns")
else:
    icon = None

version_file = None
if IS_WIN:
    version_file = str(PROJECT_ROOT / "build" / "version_info.txt")
    numbers = (VERSION.split("-")[0].split(".") + ["0", "0", "0"])[:4]
    Path(version_file).parent.mkdir(parents=True, exist_ok=True)
    Path(version_file).write_text(
        f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers=({", ".join(numbers)}), prodvers=({", ".join(numbers)})),
  kids=[
    StringFileInfo([StringTable('041F04B0', [
      StringStruct('CompanyName', 'Pavrelio contributors'),
      StringStruct('FileDescription', '{APP_NAME}'),
      StringStruct('FileVersion', '{VERSION}'),
      StringStruct('InternalName', 'pavrelio'),
      StringStruct('LegalCopyright', 'MIT License'),
      StringStruct('OriginalFilename', '{EXE_NAME}.exe'),
      StringStruct('ProductName', '{APP_NAME}'),
      StringStruct('ProductVersion', '{VERSION}')])]),
    VarFileInfo([VarStruct('Translation', [0x041F, 1200])])
  ]
)
""",
        encoding="utf-8",
    )

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=EXE_NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=icon,
    version=version_file,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name=APP_NAME if (IS_WIN or IS_MAC) else "pavrelio",
)

if IS_MAC:
    app = BUNDLE(
        coll,
        name=f"{APP_NAME}.app",
        icon=icon,
        bundle_identifier=BUNDLE_ID,
        version=VERSION,
        info_plist={
            "CFBundleName": APP_NAME,
            "CFBundleDisplayName": APP_NAME,
            "CFBundleShortVersionString": VERSION,
            "CFBundleVersion": VERSION,
            "LSApplicationCategoryType": "public.app-category.productivity",
            # pikepdf wheels: macOS 14+ on Apple Silicon, 15+ on Intel.
            "LSMinimumSystemVersion": "14.0" if platform.machine() == "arm64" else "15.0",
            "NSHighResolutionCapable": True,
            "NSHumanReadableCopyright": "MIT License · Pavrelio contributors",
            "NSRequiresAquaSystemAppearance": False,
        },
    )
