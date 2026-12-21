# Third-Party Notices

Papirus is released under the [GNU General Public License v3.0](LICENSE). The installable packages also contain
third-party software, each distributed under its own license.

## Where to find the full license texts

The exact list of components — with versions, bundled file names and the complete license texts —
is generated automatically for every platform package from the files PyInstaller actually
bundles (`scripts/notices.py`, `src/papirus/third_party.py`). Every bundled native file must
map to a known component, and license texts are scanned for the GNU GPL/LGPL. The release
workflow fails on unknown, unlicensed or disallowed copyleft components. You can read it:

- **In the app:** sidebar ⓘ → *About and licenses* → *Open source licenses*
- **On the release page:** `Papirus-<version>-<platform>-THIRD_PARTY_NOTICES.txt`
- **Inside the package:** `papirus/third_party/THIRD_PARTY_NOTICES.txt`

Standard license texts (Apache-2.0, BSD, MIT, LGPL, GPL, …) come from the
[SPDX License List](https://spdx.org/licenses/) and are stored in
[`src/papirus/licenses/`](src/papirus/licenses/).

## Overview

### All platforms

| Component | License |
|---|---|
| Python runtime (incl. OpenSSL, libffi, zlib, expat) | PSF-2.0 (+ bundled library licenses) |
| PyInstaller bootloader | GPL-2.0-or-later WITH Bootloader-exception |
| PDFium via pypdfium2 (incl. its third-party code) | BSD-3-Clause, Apache-2.0 and dependency licenses |
| Tesseract OCR | Apache-2.0 |
| sRGB2014 ICC color profile (output intent of PDF/A files) | ICC free-distribution license ([text](src/papirus/licenses/ICC-sRGB2014.txt)) |
| Inter and Manrope fonts (interface text and headings) | OFL-1.1 ([Inter](src/papirus/licenses/OFL-1.1-Inter.txt), [Manrope](src/papirus/licenses/OFL-1.1-Manrope.txt)) |
| Leptonica | BSD-2-Clause |
| Image libraries used by Leptonica: libjpeg-turbo, libpng, LibTIFF, libwebp, GIFLIB, OpenJPEG, zlib | BSD-style, MIT, Zlib, IJG, libpng, libtiff |
| FastAPI, Starlette, Uvicorn, Pydantic, AnyIO, h11, websockets, httptools, watchfiles | MIT / BSD-3-Clause |
| pypdf, pdfplumber, pdfminer.six | BSD-3-Clause / MIT |
| Pillow | MIT-CMU (+ bundled library licenses) |
| ReportLab | BSD-style (ReportLab license) |
| python-docx, python-pptx, openpyxl, XlsxWriter, lxml | MIT / BSD-3-Clause / BSD-2-Clause |
| cryptography | Apache-2.0 OR BSD-3-Clause |
| pyHanko, pyhanko-certvalidator, asn1crypto, oscrypto, tzlocal, uritools (digital signatures) | MIT |
| aiohttp, yarl, multidict, frozenlist, propcache, aiosignal, aiohappyeyeballs, attrs, tzdata (pyHanko's HTTP client and time zones) | Apache-2.0 / MIT / PSF-2.0 |
| certifi (Mozilla root certificates used to verify signatures) | MPL-2.0 |
| pywebview, bottle, proxy_tools | BSD-3-Clause / MIT |

### Windows

| Component | License |
|---|---|
| pythonnet, clr_loader | MIT |
| Microsoft Edge WebView2 SDK (loader and .NET interop) | BSD-3-Clause |
| Microsoft Visual C++ Runtime / Universal CRT | Microsoft redistributable license |

The Windows OCR engine is built from source with [vcpkg](https://vcpkg.io/) as a single static
`tesseract.exe` (`tesseract[core]`, without the optional curl and libarchive features).

### macOS

| Component | License |
|---|---|
| PyObjC | MIT |
| Homebrew-built OCR engine and libraries (Tesseract, Leptonica, image and compression libraries) | license files copied from each Homebrew package; all permissive |

### Linux

| Component | License |
|---|---|
| Qt 6 / Qt for Python (PySide6, Shiboken6), incl. Qt WebEngine (Chromium) | LGPL-3.0-only |
| QtPy | MIT |
| GCC runtime (libstdc++, libgcc) | GPL-3.0-or-later WITH GCC Runtime Library Exception |
| X11 helper libraries Qt needs (xcb-util family, xkbcommon-x11) | MIT |

The Linux OCR engine is built from source with vcpkg, statically linked like on Windows.
Other desktop system libraries (GLib, GTK, X11, fontconfig, NSS, D-Bus, …) are **not**
redistributed: the app loads them from your Linux system, as other AppImages do.

## LGPL and GPL components

The **Windows and macOS packages contain no GPL or LGPL libraries.** The release workflow enforces
this: a build fails if a copyleft component appears (the GCC runtime and PyInstaller bootloader
are covered by their exceptions).

The **Linux package** uses Qt 6 / Qt for Python under the **LGPL-3.0**. Qt is shipped unmodified,
as separate shared libraries that you may replace with your own builds (extract the AppImage with
`--appimage-extract`). The complete corresponding source code of the exact Qt and Qt for Python
version is mirrored on this project's releases as `qt-source-<version>` (for example
[qt-source-6.12.0](https://github.com/NidusByte-Tech/papirus/releases/tag/qt-source-6.12.0)),
and the Linux package notices link to it.

## Earlier releases

The downloads of **1.1.0 and 1.1.1** (all platforms) and the **Linux** downloads of **1.1.3** were
withdrawn on 30 November 2026: they lacked complete license notices and contained GPL/LGPL
libraries without their source code. Their release pages list those components. If you
downloaded one of these packages and need the corresponding source code, open an issue at
<https://github.com/NidusByte-Tech/papirus/issues> and it will be provided.

## Trademarks

“PDF” is used descriptively as the name of the ISO 32000 document format. Other product names
are trademarks of their respective owners. Papirus is not affiliated with Adobe Inc.
