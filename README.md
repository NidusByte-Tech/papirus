<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/Banners/readme-dark.png" />
    <img src="assets/Banners/readme-light.png" width="800" alt="Papirus: The Art of Documents." />
  </picture>

  <p>Papirus is an open-source desktop toolkit for editing, converting and organizing documents locally.<br />
  Free, private and cross-platform. <sub>Papirus by NidusByte</sub></p>

  <hr width="80%" />

  <p>
    <img src="https://img.shields.io/badge/%3C%2F%3E-Open%20Source-23A692?style=flat-square" alt="Open Source" />
    <img src="https://img.shields.io/badge/%E2%8A%98-Offline-23A692?style=flat-square" alt="Offline" />
    <img src="https://img.shields.io/badge/%F0%9F%9B%A1-Private-23A692?style=flat-square" alt="Private" />
    <img src="https://img.shields.io/badge/%F0%9F%96%A5-Cross--platform-23A692?style=flat-square" alt="Cross-platform" />
  </p>

  <p>
    <a href="https://github.com/NidusByte-Tech/papirus/releases/latest"><img src="https://img.shields.io/github/v/release/NidusByte-Tech/papirus?style=flat-square&amp;color=23A692&amp;include_prereleases" alt="Latest release" /></a>
    <a href="https://github.com/NidusByte-Tech/papirus/actions/workflows/ci.yml"><img src="https://github.com/NidusByte-Tech/papirus/actions/workflows/ci.yml/badge.svg" alt="CI status" /></a>
    <img src="https://img.shields.io/badge/platform-Windows%20%7C%20macOS%20%7C%20Linux-182C39?style=flat-square" alt="Windows, macOS, Linux" />
    <a href="LICENSE"><img src="https://img.shields.io/badge/license-GPL--3.0-182C39?style=flat-square" alt="GPL-3.0 License" /></a>
    <a href="https://buymeacoffee.com/berksemerci"><img src="https://img.shields.io/badge/Buy%20me%20a%20coffee-support-ffdd00?style=flat-square&amp;logo=buymeacoffee&amp;logoColor=black" alt="Buy me a coffee" /></a>
  </p>

  <p><strong>No sign-up · No cloud · No telemetry · Works fully offline</strong></p>
</div>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/home-dark.png" />
    <img src="docs/screenshots/home-light.png" width="900" alt="Papirus home screen: drop area, favourite tools and recent operations" />
  </picture>
</p>

---

> **Papirus is the next generation of [We Hate PDF](https://github.com/berksemerci/we-hate-pdf).**
> It keeps everything that app does, gets a new identity, and grows from a PDF toolbox into a
> complete document toolkit. See the [roadmap](ROADMAP.md) for what is coming.

## 🧭 Principles

| | |
|---|---|
| **Freedom** | Free forever, GPL-3.0-licensed, no accounts and no paywalled features. |
| **Privacy** | Every file is processed on your own machine. Nothing is uploaded, nothing is tracked. |
| **Simplicity** | One window, one tool at a time, sensible defaults. |
| **Independence** | Works offline on Windows, macOS and Linux, with every engine bundled. |
| **Performance** | Fast native engines, every CPU core, and large files (up to 2 GB each) streamed through temporary disk files instead of memory. |

## 🖼️ Screenshots

<table>
  <tr>
    <td width="50%">
      <img src="docs/screenshots/compress.png" alt="Compress tool with the result card, size bars and a before / after page preview" />
      <p align="center"><b>Settings on the left, your document on the right.</b><br />Results show the size saved, the time taken and what to do next.</p>
    </td>
    <td width="50%">
      <img src="docs/screenshots/search-dark.png" alt="Command search listing the password tools" />
      <p align="center"><b>Find any tool with <kbd>Ctrl</kbd> <kbd>K</kbd>.</b><br />Search tools and commands without leaving the keyboard.</p>
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="docs/screenshots/rail-dark.png" alt="Page numbers tool with the sidebar collapsed to an icon rail, in dark mode" />
      <p align="center"><b>Collapse the sidebar for more room.</b><br />Light, dark or follow the system.</p>
    </td>
    <td width="50%">
      <img src="docs/screenshots/batch.png" alt="Batch tool with the compression options of the chosen operation" />
      <p align="center"><b>Up to 200 files in one go.</b><br />Chain steps into workflows or start from a preset.</p>
    </td>
  </tr>
</table>

## ✨ Features

33 tools in four groups, all running on your own computer. Every tool is described in detail in
**[docs/FEATURES.md](docs/FEATURES.md)**.

| Group | Tools |
|---|---|
| ✏️ **Edit** | Merge · Split · Organize pages (rotate, reorder, duplicate, insert) · Compress · Page numbers & watermark · Document info · Repair · Crop · Clean up scans (blank pages, orientation, deskew, enhance) · Fill form & flatten · Annotate · Create form · Bookmarks · Attachments · Edit content |
| 🔁 **Convert** | PDF → Word · PDF → Excel · PDF → PowerPoint · PDF → images (PNG, JPG, WebP, TIFF, BMP, GIF) · Images → PDF · Text recognition (OCR, 40+ languages) · Extract text, images and tables · Office → PDF · HTML → PDF · PDF/A · Compare PDFs |
| 🛡️ **Protect & sign** | Add password (AES-256) · Remove password · Redact sensitive data (really removed, then verified) · Add signature (draw, type or upload) · Digital signature (PAdES, your own certificate) · Verify signatures offline |
| 📚 **Batch** | One tool on up to 200 files, workflows of up to 12 steps, ready-made presets, one ZIP with a report |

**Desktop experience**

- A fixed-size window that opens centred; on Windows its own minimal frame with Snap layouts and
  maximize (the taskbar stays visible). Built on the operating system's web engine (Windows: WebView2, macOS: WebKit, Linux: Qt WebEngine)
- **Home screen** with a drop area, favourite tools and your recent operations; a **Recent** page
  lists the last 30 (names and tools only, stored on this computer)
- **Command search** (`Ctrl/⌘ + K`) for every tool and for commands such as theme or settings
- Sidebar grouped as Edit, Convert, Protect & sign and Batch; it collapses to an **icon rail**
- Tool screen with the options on the left and a **page preview** on the right: zoom, page
  thumbnails and a **Before / After** switch once the result is ready
- **Result card** with the size before and after, the time taken and **next steps** that carry the
  result straight into another tool (for example Compress → Add password)
- Results are saved through the system **Save As** dialog, followed by *Show in folder* / *Open*
- Light / dark / system theme, drop files anywhere in the window
- Smart output names: `Report.pdf` → `Report-merged.pdf`, `Report.docx` …
- "Open with" support: `papirus file.pdf` or the Linux desktop entry loads files straight away
- **Settings window** (`Ctrl/⌘ + ,`): theme, interface language and the status of the external
  programs in one place
- **Missing programs, installed for you:** LibreOffice (Office → PDF), Ghostscript (PDF/A), a
  Chromium-based browser (HTML → PDF) and Tesseract (OCR, when running from source) are installed
  with the system's package manager (winget, Homebrew, apt/dnf) **after you agree once**; a
  notification shows the progress. No paths to set; a failed install can be retried from Settings
  or the tool, and each program's own download page is one click away as a fallback
- **About window:** version, license, platform, developer (NidusByte), updates and
  **Copy diagnostic info** for bug reports (a local log; nothing is sent)
- **Turkish, English and German interface**; error messages and output file names follow the selected language.
  More languages come as **language packs** (Settings → Language packs): import a `.json` pack, or
  download the translation template, translate it and import it. Texts a pack lacks are shown in English
- **One-click updates:** when a new version is released, a notice appears in the sidebar and in
  **About → Updates**. After you confirm, the package is downloaded, checked against the release's
  `SHA256SUMS.txt` and installed; the app restarts on the new version (Windows installer, macOS
  `.dmg` and Linux AppImage; portable copies open the release page)

**Keyboard shortcuts**

| Shortcut | Action |
|---|---|
| `Ctrl/⌘ + K` | Search tools and commands |
| `Ctrl/⌘ + O` | Choose files |
| `Ctrl/⌘ + Enter` | Run the selected tool |
| `Ctrl/⌘ + 1…9` | Switch between tools |
| `Ctrl/⌘ + ,` | Open settings |
| `←` / `→` | Previous / next page in the preview |
| `Esc` | Leave page-replace mode |

**Privacy and security**

- The back end listens on `127.0.0.1` only; other devices on the network cannot reach it
- `Host` header validation protects against DNS-rebinding attacks
- Files up to 64 MB are kept in memory only. Larger ones are spooled to a private temporary folder
  (owner-only, random file names) that each file leaves as soon as it is no longer needed and that
  is removed when the app closes; leftovers of a crashed run are cleaned up at the next start.
  OCR's temporary page images are deleted as soon as it finishes
- Excel output is protected against formula injection
- No external fonts, CDNs, analytics or telemetry
- Network access only for: the optional update check (reads the latest version number from GitHub;
  turn it off under **About → Updates**), an update you confirmed, and installing a missing external
  program through the system's package manager. No documents or personal data are ever sent.
  Details: [Privacy Policy](PRIVACY.md)
- Every package ships the licenses of all bundled third-party software
  ([THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)); the app lists them, with links, under
  **About → Open source software**

## 📦 Download and install

Ready-to-use packages are on the [GitHub Releases](https://github.com/NidusByte-Tech/papirus/releases/latest)
page. Python is not required.

| Platform | File | Notes |
|---|---|---|
| 🪟 Windows 10/11 (x64) | `Papirus-<version>-windows-x64-setup.exe` | Installer; no admin rights needed |
| 🪟 Windows (portable) | `Papirus-<version>-windows-x64-portable.zip` | No installation |
| 🍎 macOS 14+ Apple Silicon | `Papirus-<version>-macos-arm64.dmg` | M1–M4 |
| 🍎 macOS 15+ Intel | `Papirus-<version>-macos-x86_64.dmg` | Intel Macs |
| 🐧 Linux x86_64 | `Papirus-<version>-linux-x86_64.AppImage` | Runs on most distributions |
| 🐧 Linux x86_64 | `Papirus-<version>-linux-x86_64.tar.gz` | Run from the extracted folder |

Every release includes a `SHA256SUMS.txt` file.

### External programs

Office → PDF, PDF/A and HTML → PDF use LibreOffice, Ghostscript and a Chromium-based browser that
Papirus does not ship. When one is missing, the desktop app asks once whether it may install
missing programs; if you agree, it installs them with the system's package manager (Windows:
winget, macOS: Homebrew, Linux: apt/dnf through `pkexec`) and shows a notification; the operating
system may ask for permission. Ghostscript on Windows comes from Artifex's official installer,
verified against its published SHA-256. A failed install is retried at most once a day. Under
**Settings → External programs** you can switch automatic installation on or off, retry, or open
a program's download page (for example on a Mac without Homebrew). Nothing is installed when
Papirus runs in a browser (`--browser`).

### Windows

Run the installer. While packages are unsigned, SmartScreen may show *"Windows protected your PC"*:
choose **More info → Run anyway**. The app uses the Microsoft Edge WebView2 runtime that ships with
Windows 10/11; if it is missing, the installer offers the download page.

### Text recognition (OCR)

The Tesseract OCR engine and its English + Turkish language data are **included in every package**
(Windows, macOS, Linux), so there is nothing extra to install.

Only when running from source (`uv run papirus`) does Tesseract need to be on the system; the app
installs it automatically, or you can do it yourself:

```bash
winget install UB-Mannheim.TesseractOCR                   # Windows
brew install tesseract tesseract-lang                     # macOS
sudo apt install tesseract-ocr tesseract-ocr-tur          # Ubuntu / Debian
```

To use a different Tesseract binary, set the `PAPIRUS_TESSERACT=/path/to/tesseract` environment variable.

### macOS

Open the `.dmg` and drag **Papirus** into *Applications*. For builds that are not notarized,
right-click the app and choose **Open** the first time, or run:

```bash
xattr -dr com.apple.quarantine "/Applications/Papirus.app"
```

### Linux

```bash
chmod +x Papirus-*-linux-x86_64.AppImage
./Papirus-*-linux-x86_64.AppImage
```

AppImages need FUSE 2 (Ubuntu 22.04+: `sudo apt install libfuse2`). Without FUSE, run it with the
`APPIMAGE_EXTRACT_AND_RUN=1` environment variable.

## 🧰 Running from source

Requirements: Python **3.12+**; the recommended package manager is [`uv`](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/NidusByte-Tech/papirus.git
cd papirus
uv sync --extra dev
uv run papirus
```

Optional: `uv sync --extra dev --extra native` also builds the Rust accelerators in `native/`
(needs a [Rust toolchain](https://rustup.rs)); without them PDF comparison uses a slower
pure-Python diff. Release packages always include them.

With `pip`:

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
papirus
```

| Command | Description |
|---|---|
| `papirus` | Opens the desktop window (falls back to the browser if no webview is available) |
| `papirus a.pdf b.pdf` | Loads files on start-up |
| `papirus --browser` | Opens in the default browser |
| `papirus --no-browser` | Starts the local API only |
| `papirus --port 9000` | Preferred port (the next free one is used if it is taken) |
| `papirus --version` | Prints the version |

## 🛠️ Building and packaging

PyInstaller does not cross-compile, so each package is built on its own operating system. One
command builds the app and that platform's installer:

```bash
uv sync --extra build
uv run python scripts/build.py
```

| Platform | Extra tools | Output (`dist/`) |
|---|---|---|
| Windows | [Inno Setup 6](https://jrsoftware.org/isdl.php) (portable ZIP only without it), Tesseract built with vcpkg (see below) | `*-setup.exe`, `*-portable.zip` |
| macOS | Xcode command line tools, `brew install tesseract dylibbundler` | `*.dmg` |
| Linux | `appimagetool` (downloaded automatically), `libfuse2`, Tesseract built with vcpkg | `*.AppImage`, `*.tar.gz` |

On Windows and Linux, build Tesseract without its optional curl/libarchive features (so no GPL/LGPL
libraries end up in the package) and point the build at it:

```bash
vcpkg install "tesseract[core]" --triplet pav-x64-windows --overlay-triplets packaging/vcpkg/triplets   # or pav-x64-linux
export VCPKG_INSTALLED_DIR=<vcpkg>/installed/pav-x64-windows
export TESSERACT_EXE=$VCPKG_INSTALLED_DIR/tools/tesseract/tesseract.exe
```

The build script copies Tesseract into the package together with only the libraries it needs and
the `eng`/`tur`/`osd` language data, then checks that the copy runs on its own. It also generates
the third-party license notices; in CI the build fails on any unlicensed or copyleft component. Use
`--no-tesseract` to build without OCR, and `--skip-package` to produce only the PyInstaller folder.

## 🚀 Releasing

The GitHub Actions workflows are split by job:

| Workflow | Runs on | What it does |
|---|---|---|
| [`ci.yml`](.github/workflows/ci.yml) | every push to `main`, every pull request | Code quality (Ruff, JavaScript syntax, Rust licence notice) and the tests on Windows, macOS and Linux |
| [`build.yml`](.github/workflows/build.yml) | by hand (*Actions → Build → Run workflow*) | Builds and smoke-tests the Windows x64, macOS Apple Silicon, macOS Intel and Linux x86_64 packages (all or one platform) and keeps them as workflow artifacts |
| [`release.yml`](.github/workflows/release.yml) | a pushed `v*` tag | Runs `ci.yml`, then `build.yml` with signing, then publishes all packages and `SHA256SUMS.txt` as a GitHub Release |
| [`site.yml`](.github/workflows/site.yml) | after a release | Rebuilds nidusbyte.com |

The smoke tests remove the system Tesseract to prove each package uses its own OCR engine.
To publish a release:

```bash
# bump __version__ in src/papirus/__init__.py first
git tag v1.2.1
git push origin v1.2.1
```

### Code signing (optional)

Unsigned packages work, but Windows SmartScreen and macOS Gatekeeper show a warning on first launch.
Signing is already wired up: as soon as you add the certificates under **Settings → Secrets and
variables → Actions**, `release.yml` signs the packages automatically (manual builds sign only when *sign* is ticked). Without secrets, macOS packages
are ad-hoc signed and Windows packages are unsigned.

**Windows (Authenticode)** — requires a code-signing certificate (OV/EV):

| Secret | Contents |
|---|---|
| `WINDOWS_CERTIFICATE` | Base64-encoded `.pfx` (`[Convert]::ToBase64String([IO.File]::ReadAllBytes("cert.pfx"))`) |
| `WINDOWS_CERTIFICATE_PASSWORD` | `.pfx` password |

The app `.exe` and the installer are signed with `signtool` (SHA-256, timestamped). To sign locally,
run `scripts/build.py` with the `WINDOWS_CERTIFICATE_PFX` (file path) and
`WINDOWS_CERTIFICATE_PASSWORD` environment variables.

**macOS (Developer ID + notarization)** — requires an Apple Developer Program membership:

| Secret | Contents |
|---|---|
| `MACOS_CERTIFICATE` | Base64-encoded *Developer ID Application* `.p12` certificate |
| `MACOS_CERTIFICATE_PASSWORD` | `.p12` password |
| `MACOS_CODESIGN_IDENTITY` | e.g. `Developer ID Application: Your Name (TEAMID)` |
| `APPLE_ID`, `APPLE_TEAM_ID`, `APPLE_APP_PASSWORD` | Apple account and app-specific password for notarization |

## 🔌 Local HTTP API

The interface talks to the same local API, which is reachable on `127.0.0.1` only. The OpenAPI
schema is served at `/openapi.json`. Send `X-Lang: en` (or the code of an installed language pack,
such as `de`) to get error messages and file names in that language (Turkish is the default).

| Method | Path | Form fields | Description |
|---|---|---|---|
| `GET` | `/api/health` | — | Status, version and mode |
| `POST` | `/api/documents` | `file` | Registers a PDF for previews (in memory, or in a private temp file when large); returns its id, page count and metadata |
| `GET` | `/api/documents/{id}/pages/{n}/thumbnail?width=` | — | Page thumbnail (JPEG) |
| `DELETE` | `/api/documents/{id}` | — | Drops a preview document (and its temp file, if any) |
| `POST` | `/api/page-count` | `file` | Page count |
| `POST` | `/api/merge` | `files` | Merges PDFs in upload order |
| `POST` | `/api/split` | `file`, `groups` | Returns groups such as `1-3; 4,6; 5` in a ZIP |
| `POST` | `/api/organize` | `files`, `pages` | New PDF from `1:1-3; 2:all; 1:7@90` (`@90/180/270` rotates) |
| `POST` | `/api/compress` | `file`, `level`, optional `quality` (30-95), `dpi` (`72`/`96`/`150`/`200`/`300`/`original`), `grayscale`, `lossless`, `strip_metadata`, `strip_extras` | `level` (`light`, `balanced`, `strong`) alone is the simple preset. Any advanced field switches to the advanced path (real-size DPI downsampling, structure clean-up). The `X-Papirus-Compress` header carries a JSON breakdown (`images`: `recompressed`, `downsampled`, `skipped`, `saved_bytes`; `structure_saved_bytes`, `merged_streams`, `lossless`, `unchanged`) |
| `POST` | `/api/crop` | `file`, `mode` (`margins`/`auto`), `top`, `right`, `bottom`, `left` (mm, 0-200), `padding` (mm), `pages`, `permanent` | Sets each page's crop box (media box too with `permanent`); header `X-Papirus-Crop` = JSON `pages`, `cropped`, `skipped` |
| `POST` | `/api/crop/preview` | `document_id`, `page`, `padding` | Auto-trim preview for one registered page: its size and the margins (points, displayed sides) that would be cut |
| `GET` | `/api/documents/{id}/pages/{n}/geometry` | — | Displayed size (points) and rotation of a page, for the crop overlay |
| `POST` | `/api/scan/analyze` | `document_id` or `file`, `blank_sensitivity` (`low`/`medium`/`high`), `auto_rotate`, `deskew`, `orient_confidence` | Detections per page without changing anything: `pages[]` with `page`, `kind` (`scan`/`text`/`vector`/`empty`), `blank` and `ink_percent`, `orientation` (`angle`, `confidence`, `source` `text`/`ocr`, `apply`), `skew` (degrees, positive = counter-clockwise) and `deskew`; plus `blank` (page numbers) and `tesseract` |
| `POST` | `/api/scan/clean` | `file`, `remove_blank`, `blank_sensitivity`, `blank_report_only`, `auto_rotate`, `deskew`, `enhance`, `mode` (`color`/`gray`/`bw`), `dpi` (`150`/`200`/`300`/`original`), optional `orient_confidence` (default 5), `despeckle` (default on), `sharpen`, `keep_pages` (blank candidates to keep) | Runs the selected steps page by page and returns the PDF (`…-iyilestirilmis.pdf` / `…-cleaned.pdf`); header `X-Papirus-Scan` = JSON `pages`, `blank`, `removed`, `rotated` (`[page, degrees, source]`), `deskewed` (`[page, degrees]`), `enhanced`, `rasterized`, `mode`, `dpi`, `tesseract`, `failed` (lists are capped at 200 entries, with `*_count` totals) |
| `POST` | `/api/stamp` | `file`, `page_numbers`, `watermark`, … | Page numbers and watermark |
| `POST` | `/api/metadata` | `file`, `title`, `author`, `subject`, `keywords`, `creator` | Writes document info |
| `POST` | `/api/convert/word` | `file`, `mode` | `fidelity` or `editable` DOCX |
| `POST` | `/api/convert/excel` | `file` | Tables to XLSX |
| `POST` | `/api/convert/powerpoint` | `file`, `mode` (`fidelity` \| `editable`), `dpi` (`72`/`100`/`150`/`200`/`300`), `pages`, `notes` | PDF to PPTX, a slide per page (named `<name>.pptx`) |
| `POST` | `/api/convert/images` | `file`, `format` (`png`, `jpg`, `webp`, `tiff`, `bmp`, `gif`), `dpi`, `pages`, `quality` (1–100, 0 = default), `lossless` (WebP), `compression` (TIFF: `lzw`, `deflate`, `jpeg`, `none`; 1-bit pages use CCITT G4), `multipage` (TIFF: one file), `color_mode` (`color`, `gray`, `bw`), `threshold` (1–255, for `bw`) | Pages as one image or a ZIP (`…-gorsel.<ext>` / `…-image.<ext>`; one `.tiff` with `multipage`) |
| `POST` | `/api/bookmarks/list` | `file` or `document_id` | JSON: `bookmarks` (nested: `title`, `page`, `view`, `top`, `left`, `zoom`, `open`, `bold`, `italic`, `color`, `external`, `children`), `count`, `pages`, `show_on_open`, `signatures` |
| `POST` | `/api/bookmarks/save` | `file`, `tree` (JSON, same shape; `[]` removes), `show_on_open`, `allow_breaking_signatures` | PDF with the new outline (`…-yer-imli.pdf` / `…-bookmarked.pdf`); header `X-Papirus-Bookmarks` = JSON `bookmarks`, `signatures` |
| `POST` | `/api/bookmarks/detect` | `file` or `document_id`, `mode` (`headings` \| `pages`), `pages`, `max_levels`, `every` | JSON proposal (`bookmarks`, `count`); nothing is written |
| `POST` | `/api/attachments/list` | `file` or `document_id` | JSON: `attachments[]` (`id`, `name`, `safe_name`, `source` `embedded` \| `annotation`, `page`, `description`, `size`, `mime`, `created`, `modified`, `relationship`, `checksum`, `dangerous`), `pdfa`, `signatures` |
| `POST` | `/api/attachments/save` | `file`, `files` (up to 50, ≤ 100 MB each), `metadata` (JSON list: `description`, `relationship`), `delete` (JSON list of ids), `renames` (JSON `{id: name}`), `allow_breaking_signatures` | PDF (`…-ekli.pdf` / `…-with-attachments.pdf`); header `X-Papirus-Attachments` = JSON `added`, `deleted`, `renamed`, `signatures`, `pdfa`, `pdfa_broken` |
| `POST` | `/api/attachments/extract` | `file` or `document_id`, `names` (JSON list of ids) or `all` | The file (`application/octet-stream`, sanitised name) or a ZIP (`…-ekler.zip` / `…-attachments.zip`) |
| `POST` | `/api/images-to-pdf` | `files`, `page_size`, `orientation`, `margin` | PDF from images |
| `POST` | `/api/convert/office` | `files`, `merge` | Word / Excel / PowerPoint / OpenDocument / RTF / CSV to PDF with the installed LibreOffice: a PDF for one file, a ZIP of PDFs for several, one PDF with `merge=true` (max 30 files, 256 MB each) |
| `GET` | `/api/office/status?refresh=` | — | LibreOffice status: `available`, `version`, `path`, `source` (`env` or `auto`) |
| `POST` | `/api/convert/html` | `files` (`.html`, `.htm`, `.zip`; max 30, 64 MB per page / 256 MB per ZIP), `entry` (page inside a ZIP), `paper` (`a4` default, `letter`, `a3`, `legal`), `orientation` (`portrait`, `landscape`), `margins` (`none`, `narrow`, `normal`), `background` (default true), `scale` (25–200, default 100), `javascript` (default false), `merge` | Local HTML to PDF with the installed Chromium-based browser, network blocked: a PDF for one input, a ZIP of PDFs for several, one PDF with `merge=true`. A ZIP with several pages and no `entry` answers `409` with `{detail, candidates[]}` |
| `GET` | `/api/html/status?refresh=` | — | Browser status: `available`, `version`, `path`, `source` (`env` or `auto`) |
| `GET` | `/api/pdfa/status?refresh=` | — | Ghostscript status: `available`, `version`, `path`, `source`, `too_old` (version of an installed Ghostscript older than 9.55), `min_version` |
| `POST` | `/api/pdfa` | `file`, `level` (`2b` default, `3b`, `1b`) | PDF/A with the installed Ghostscript (`…-pdfa.pdf`); header `X-Papirus-Pdfa` = JSON self-check (`label`, `part`, `conformance`, `output_intent`, `encrypted`, `javascript`, `unembedded_fonts`, `pages`, `gs_version`) |
| `POST` | `/api/ocr` | `file`, `languages`, `mode` | Searchable PDF (`tur+eng`, `skip-text`/`all`) |
| `POST` | `/api/repair` | `file` | Rebuilt PDF; the `X-Papirus-Repair` header carries a JSON report (`pages`, `recovered`, `warning_count`, `warnings`) |
| `POST` | `/api/extract` | `file`, `mode`, `layout`, `pages` | `mode` is `text` (TXT), `images` (ZIP) or `tables` (ZIP of CSV); `layout` keeps the page layout (text only); `pages` e.g. `1-3,5` |
| `POST` | `/api/redact/preview` | `file` or `document_id`, `terms` (one per line), `case_insensitive` (default on), `whole_word`, `regex`, `presets` (`email,phone,tckn,iban,card,date`), `pages` | Finds matches on the text layer without changing anything: `matches` (`id`, `page`, `kind`, `text`, masked `preview`, `boxes`), `truncated`, and `warnings` for pages where pdfplumber sees text the search could not locate. Boxes are **displayed points**: origin at the top left of the visible page (CropBox clipped to MediaBox, after `/Rotate`), y down; the same system as `/geometry`. User regular expressions run in a separate process that is killed after 5 s |
| `POST` | `/api/redact` | `file`, `boxes` (JSON `[{page, x0, y0, x1, y1}]` or `[page, x0, y0, x1, y1]` in displayed points; `page` may be `"all"`), optional `terms` (JSON `[{page, text}]`: the kept matches, used to clean bookmarks etc. and to verify), `fill` (`black`/`white`), `label`, `strip_metadata` (default `true`) | Permanently removes the content under the boxes and verifies the result; header `X-Papirus-Redact` = JSON `pages`, `text_items`, `glyphs`, `images`, `images_dropped`, `annotations`, `bookmarks`, `fallbacks`, `fallback_kinds`, `verified`, `checks`. 422 and no file if verification fails. Files up to 256 MB |
| `POST` | `/api/protect` | `file`, `user_password`, `owner_password`, `allow_print`, `allow_copy`, `allow_modify` | AES-256 encrypted PDF |
| `POST` | `/api/unlock` | `file`, `password` | Unprotected copy of an encrypted PDF |
| `POST` | `/api/forms/fields` | `file` or `document_id` | AcroForm fields: `xfa` (`none`/`hybrid`/`only`), `signatures`, `pages` and `fields[]` with `name` (fully qualified), `type` (`text`, `multiline`, `checkbox`, `radio`, `combo`, `list`, `signature`), `value`, `required`, `readonly`, `max_length`, `options`, `widgets[]` (`page`, `rect` in displayed points, `export` for checkboxes / radios) |
| `POST` | `/api/forms/fill` | `file`, `values` (JSON `{name: value}`: text, `true`/`false`, export value, list of values), `flatten`, `flatten_all`, `allow_breaking_signatures`, `check_required` | Filled PDF (`…-dolduruldu.pdf` / `…-filled.pdf`); without values and with `flatten=true` it only flattens (`…-duzlestirildi.pdf` / `…-flattened.pdf`); header `X-Papirus-Forms` = JSON (`filled`, `flattened`, `missing_required`, `skipped_readonly`, `xfa_removed`, `signatures`) |
| `POST` | `/api/compare` | `old` + `new` (or `old_id` + `new_id` of registered documents), `mode` (`text`/`visual`/`both`), `pages`, `dpi` (50-200), `tolerance` (0-255) | JSON report: `summary` counts, `pairs[]` (matched, added, removed pages) and `changes[]` (`kind`: `inserted`, `deleted`, `changed`, `visual`, `page_added`, `page_removed`, `size`; `old` / `new` parts with `page` and `boxes` in displayed points) |
| `POST` | `/api/annotate` | `file` (or `document_id`), `items` (JSON list: `highlight` `underline` `strikeout` with `quads`, `note`, `freetext`, `ink`, `rect`, `ellipse`, `line`, `arrow`, `stamp`; displayed points), `delete` (ids), `edits` (`{id: {contents}}`), `author`, `flatten`, `flatten_all`, `allow_breaking_signatures` | Annotated PDF (`…-aciklamali.pdf` / `…-annotated.pdf`); header `X-Papirus-Annotate` = JSON |
| `GET` / `POST` | `/api/annotations` | `document_id` (or `file`) | JSON: existing annotations (`id`, `page`, `type`, `author`, `contents`, `date`, `rect`) |
| `POST` | `/api/annotate/words` | `document_id` (or `file`), `page` | JSON: words with displayed-point boxes and a line number |
| `POST` | `/api/edit/objects` | `document_id` (or `file`), `page` | JSON: text lines (id, text, box, baseline, size, font, colour, `encoding` full / subset / none, `charset`), images and path groups in displayed points |
| `POST` | `/api/edit/apply` | `file` (or `document_id`), `items` (JSON: `add_text`, `add_image` (`image` = index into `images`), `add_shape`, `delete` (`target` text / image / path, `id`), `replace_text` (`id`, `text`)), `images` (PNG / JPEG uploads), `allow_breaking_signatures` | Edited PDF (`…-duzenlendi.pdf` / `…-edited.pdf`); header `X-Papirus-Edit` = JSON with the method per item (`in_place` / `replaced_with_new_font` / `added` / `deleted`) |
| `POST` | `/api/forms/create` | `file` (or `document_id`), `fields` (JSON specs; `replace` + `geometry_only` edits an existing field), `delete` (names), `allow_breaking_signatures` | PDF with the new AcroForm fields (`…-form.pdf`) |
| `POST` | `/api/forms/describe` | `file` (or `document_id`) | Like `/api/forms/fields` plus tooltip, font size, alignment, colours, date format |
| `GET` | `/api/documents/{id}/pages/{n}/image` | `width` (160-2400) | JPEG of the page for the editor |
| `POST` | `/api/compare/report` | same as `/api/compare` | PDF: summary page(s) + the new document with highlight annotations (`…-karsilastirma.pdf` / `…-comparison.pdf`) |
| `POST` | `/api/sign/image` | `mode` (`draw` \| `text` \| `upload`), `file` (the canvas PNG or an uploaded PNG/JPG), `name` + `color` (for `text`) | The signature picture as a transparent, trimmed PNG (a light background becomes transparent, margins are cut, longest side ≤ 1600 px); the typed name uses an oblique Unicode system font |
| `POST` | `/api/sign/visual` | `file`, `image` (PNG), `placements` (JSON `[{page, x, y, w, h}]` in displayed points, origin top left of the visible page, `page` may be `"all"`), `name`, `show_date` | Stamps the picture (image with `/SMask`; `/Rotate` and CropBox handled) as `…-imzali.pdf` / `…-signed.pdf`; header `X-Papirus-Sign` = JSON `pages`, `placements`, `replaced_signatures` (digital signatures the rewrite invalidated). Not a cryptographic signature |
| `POST` | `/api/sign/digital` | `file`, `certificate` (`.p12`/`.pfx`), `password`, `reason`, `location`, `contact`, `certify` (`true` for a certification signature), `permission` (`no_changes` \| `form_filling` \| `form_filling_and_annotations`), `timestamp_url` (empty = no network), `placement` (JSON `{page, x, y, w, h}`; makes it visible), `image`, `show_name`, `show_date` | PAdES B-B signature appended as an incremental update (`…-dijital-imzali.pdf` / `…-digitally-signed.pdf`); header `X-Papirus-Sign` = JSON `field`, `signer`, `certified`, `permission`, `visible`, `timestamped`, `existing_signatures`. Form fields only (never the URL); wrong password gives one generic 422. Encrypted PDFs are refused; files up to 256 MB |
| `POST` / `GET` | `/api/verify` | `file` (POST) or `document_id` (GET) | JSON report: `count`, `trust` (`mozilla_roots`, `user_roots`), `message` (when there are no signatures) and `signatures[]` with `signer`, `issuer`, `signing_time`, `timestamp_time`, `integrity`, `coverage` (`entire_file` \| `revision` \| `partial` \| `unclear`), `later_changes`, `docmdp_ok`, `kind` (`approval` \| `certification`), `docmdp_level`, `trusted`, `trust_problem`, `revocation`, `verdict` (`trusted` \| `untrusted` \| `invalid`), `reasons`, `notes` |
| `GET` / `POST` | `/api/settings/trust` | — / `file` (`.cer`, `.crt`, `.pem`, `.der`) | The trust anchors you added (subject, issuer, validity, id) / adds the certificates of a file (files with private keys are refused) |
| `DELETE` | `/api/settings/trust/{id}` | — | Removes one of your trust anchors |
| `POST` | `/api/batch` | `files` (max 200, 20 GB total), `operation` (`compress`, `protect`, `unlock`, `repair`, `crop`, `scan`, `stamp`, `metadata`, `rotate`, `images`, `extract`, `ocr`, `office`, `flatten`, `powerpoint`), `options` (JSON object with the field names of the matching single-file endpoint, e.g. `{"level":"strong"}`; `rotate` takes `angle` 90/180/270; `metadata` only sets the non-empty fields and replaces `{name}` with the file name) | Queues a background job and answers at once with `{job_id}`. One job runs at a time; more than 3 waiting jobs are refused (422). A file the operation cannot accept (wrong type, too large) becomes a failed item, the rest still run |
| `POST` | `/api/batch` with `operation=pipeline` | `files`, `options` = `{"steps": [{"operation": "repair", "options": {}}, {"operation": "compress", "options": {"level": "strong"}}]}` (1–12 steps, each validated like a single operation; Office / HTML only first, `images` / `extract` / `powerpoint` only last) | A workflow: the steps run one after the other on every file. Outputs are named `…-islenmis.pdf` / `…-processed.pdf` (a non-PDF last step keeps its own name), the ZIP `toplu-is-akisi.zip` / `batch-workflow.zip`; a step error names the step (`Step 2: …`), and status carries `steps` |
| `GET` | `/api/languages` | — | Installed language packs: `{languages: [{code, name, english_name, builtin, ui, errors, removable, overrides_builtin}]}` |
| `GET` | `/api/languages/{code}` | — | `{code, name, ui}`: the pack's interface texts |
| `GET` | `/api/languages/template` | optional `code` | The server part of a pack for translators (`errors`, `suffixes`, `server`), in English or in `code`'s texts |
| `POST` | `/api/languages` | `file` (.json, at most 4 MB) | Imports a language pack (checked; unsafe or unknown entries are dropped); a pack with the code of a built-in one overrides it |
| `DELETE` | `/api/languages/{code}` | — | Deletes an imported pack (built-in packs cannot be deleted) |
| `GET` | `/api/presets` | — | `{presets: [{id, name, description, steps, needs_password, kind, available, missing}]}` in the request language (`X-Lang`); `steps` are ready for `operation=pipeline`, `missing` lists engines that are not installed |
| `GET` | `/api/batch/{job_id}` | — | `{state: queued\|running\|done\|cancelled\|failed, total, done, failed, current, items: [{name, state, error?, output_name?, size?}], result_name}`; `done` counts processed files (including failed ones), item `state` is `queued`, `running`, `done`, `failed` or `cancelled`, errors are localized (`X-Lang`) |
| `POST` | `/api/batch/{job_id}/cancel` | — | Stops before the next file (a file already being processed is finished); the result ZIP then holds the finished outputs |
| `GET` | `/api/batch/{job_id}/result` | — | ZIP of all outputs plus `rapor.txt` / `report.txt` (named `toplu-<islem>.zip` / `batch-<operation>.zip`); 422 while the job is still running. In the desktop app it goes through the native save dialog like every other result |
| `DELETE` | `/api/batch/{job_id}` | — | Deletes the job and its temp files (also done 2 h after it ended and when the app exits) |
| `GET` | `/api/ocr/status` | — | Tesseract status and installed languages |
| `GET` | `/api/ocr/languages` | — | The downloadable OCR languages with `installed`, `state` (`idle`/`downloading`/`installed`/`error`), `progress`, `size`, `error` |
| `POST` | `/api/ocr/languages/{code}` | — | Start the background download of one language (202); size and SHA-256 are verified against the pinned catalog |
| `DELETE` | `/api/ocr/languages/{code}` | — | Remove a downloaded language or cancel its download (bundled ones cannot be removed) |
| `GET` | `/api/update-check` | — | Compares with the latest GitHub release (`can_install` when this copy can update itself) |
| `POST` | `/api/update/install` | — | Desktop app only: download, verify and install the latest release (202) |
| `GET` | `/api/update/status` | — | Update job: `state` (`idle`/`downloading`/`verifying`/`installing`/`failed`), `progress`, `error` |
| `GET` | `/api/dependencies` | — | External programs: `installer` (winget/brew/apt/dnf or none), `can_install` (desktop app with a package manager), `running`, per program `state`, `error` and download `url` |
| `POST` | `/api/dependencies/install` | `ids` (optional; default: every missing one) | Desktop app only: install missing external programs in the background (202) |
| `GET` | `/api/diagnostics` | — | `text`: version, system, program status and the end of the local log |

```bash
papirus --no-browser --port 8000 &
curl -X POST http://127.0.0.1:8000/api/merge \
  -F "files=@first.pdf" -F "files=@second.pdf" -o merged.pdf
```

## 🗃️ Project layout

```text
papirus/
├── .github/workflows/ci.yml                 # Lint and tests on every push / pull request
├── .github/workflows/build.yml              # Manual platform builds (reused by release.yml)
├── .github/workflows/release.yml            # v* tag: tests, signed builds, GitHub release
├── assets/                                  # Brand kit: logos, app icons, banners, fonts (see assets/README.md)
├── docs/
│   ├── FEATURES.md                          # Every tool in detail
│   └── screenshots/                         # README screenshots (scripts/screenshots.py)
├── packaging/
│   ├── windows/installer.iss                # Inno Setup installer
│   └── linux/                               # AppImage AppRun and .desktop entry
├── native/                                  # Rust/PyO3 accelerators (papirus_native, optional)
├── scripts/
│   ├── build.py                             # Per-platform build + packaging
│   ├── launcher.py                          # PyInstaller entry point
│   └── screenshots.py                       # Retakes the README screenshots (headless Edge / Chrome)
├── src/papirus/
│   ├── static/                              # Interface (HTML, CSS, JS, translations)
│   ├── __main__.py                          # Command line and start-up modes
│   ├── desktop.py                           # Native window and save-dialog bridge
│   ├── winframe.py                          # Custom window frame on Windows (move, resize, Snap)
│   ├── app.py                               # FastAPI endpoints
│   ├── engine.py                            # pikepdf/QPDF engine: open, save, page assembly
│   ├── workers.py                           # Shared multi-core worker pool
│   ├── parallel_tasks.py                    # Per-page tasks run in worker processes
│   ├── text_tasks.py                        # Per-page pdfplumber tasks (text, tables, Excel, Word, headings)
│   ├── native.py                            # Optional Rust accelerators, with Python fallbacks
│   ├── pdf_service.py                       # Merge, split, organize
│   ├── compress_service.py                  # Compression: images, DPI, structure clean-up
│   ├── crop_service.py                      # Crop pages: margins and auto-trim
│   ├── scan_service.py                      # Clean up scan: blank pages, orientation, deskew, enhancement
│   ├── scan_engine.py                       # Scan image algorithms (NumPy + Pillow)
│   ├── scan_tasks.py                        # Per-page scan tasks run in worker processes
│   ├── presets_service.py                   # Ready-made presets (data/presets.json)
│   ├── languages.py                         # Interface language packs (data/languages, user packs)
│   ├── batch_service.py                     # Batch processing: operation registry, workflows (pipelines), background jobs, result ZIP
│   ├── redact_service.py                    # Redaction: boxes, document clean-up, verification
│   ├── redact_engine.py                     # Redaction: content-stream surgery, glyph and image removal
│   ├── redact_search.py                     # Redaction: terms, presets, validators, safe regex
│   ├── signature_image.py                   # Signatures: draw / typed / uploaded picture -> transparent PNG
│   ├── sign_visual.py                       # Signatures: stamp the picture (placements, /Rotate, CropBox)
│   ├── sign_digital.py                      # Signatures: PAdES signing with pyHanko (incremental update)
│   ├── verify_service.py                    # Signatures: offline verification and verdicts
│   ├── trust_store.py                       # Signatures: Mozilla roots (certifi) + user-added trust anchors
│   ├── conversion_service.py                # Word and Excel conversion
│   ├── forms_core.py                        # Forms: field tree, types, widgets, displayed rectangles
│   ├── forms_appearance.py                  # Forms: appearance streams (ReportLab, embedded Unicode font)
│   ├── forms_service.py                     # Forms: list, fill and flatten (QPDF flattener)
│   ├── compare_service.py                   # Compare PDFs: word diff, page pairing, visual diff, report PDF
│   ├── compare_tasks.py                     # Per-page comparison tasks run in worker processes
│   ├── pptx_service.py                      # PDF → PowerPoint (python-pptx)
│   ├── pptx_tasks.py                        # Per-page slide content, run in worker processes
│   ├── tools_service.py                     # Numbers, watermark, metadata, image conversion
│   ├── security_service.py                  # Add and remove PDF passwords
│   ├── ocr.py                               # Searchable PDFs with Tesseract
│   ├── ocr_languages.py                     # Pinned catalog + verified opt-in OCR language downloads
│   ├── ghostscript.py                       # PDF/A through the user's own Ghostscript
│   ├── dependencies.py                      # Consent-based installation of LibreOffice, Ghostscript, browser, Tesseract
│   ├── diagnostics.py                       # Local log file and the diagnostic report
│   ├── browser.py                           # Finding an installed Edge / Chrome / Chromium
│   ├── html_service.py                      # Local HTML / ZIP -> PDF with that browser, network blocked
│   ├── preview.py                           # Page thumbnails (PDFium)
│   ├── updates.py                           # GitHub release check, verified download and self-update
│   ├── i18n.py                              # English API messages
│   ├── fonts.py                             # Unicode font lookup for stamps
│   ├── spool.py                             # Large-file spooling: RAM below 64 MB, private temp files above
│   ├── store.py                             # Size-limited store for previews and saved results
│   ├── ranges.py                            # Page range parsing
│   └── errors.py                            # User-safe error type
├── tests/
├── pyproject.toml
└── papirus.spec                            # PyInstaller recipe (Windows/macOS/Linux)
```

## 🧪 Development

```bash
uv sync --extra dev
uv run pytest                      # tests
uv run ruff check src tests scripts
node --check src/papirus/static/app.js
uv run papirus --browser       # inspect the UI with browser dev tools
```

| Layer | Technology |
|---|---|
| Desktop window | pywebview (WebView2 / WebKit / Qt WebEngine) |
| Local API | FastAPI, Uvicorn |
| PDF engine | pikepdf / QPDF (structure, passwords, repair-tolerant reading) |
| PDF reading/writing | pypdf, pdfplumber |
| Accelerators | Rust (PyO3, maturin): word diff for PDF comparison |
| Page rendering | pypdfium2, Pillow |
| Numbers, watermark, images → PDF | ReportLab |
| Digital signatures | pyHanko, pyhanko-certvalidator (MIT); trust roots from certifi (Mozilla, MPL 2.0) |
| Text recognition | Tesseract OCR (Apache 2.0, bundled) |
| PDF/A | Ghostscript on your computer (AGPL; not bundled: installed on demand from Artifex's official installer / package manager) with the ICC sRGB2014 profile (free distribution) |
| HTML → PDF | Edge, Chrome or Chromium on your computer (not bundled; installed on demand through the package manager) |
| OCR language packs | `tessdata_fast` models (Apache 2.0), downloaded on request from the official repository and checksum-verified |
| Scan clean-up | NumPy (BSD) and Pillow; no OpenCV |
| Office → PDF | LibreOffice on your computer (MPL 2.0; not bundled: installed on demand through the package manager) |
| Word / Excel | python-docx, openpyxl |
| Packaging | PyInstaller, Inno Setup, hdiutil, appimagetool |

## ⚠️ Known limitations

- **Edit content.** Existing text is replaced line by line (no paragraph reflow) and existing objects cannot be moved. Embedded subset fonts only offer the letters already used on the page, so other letters switch the line to a system font (shown after saving); Type 3 fonts, text in patterns and text converted to outlines are not editable. Added text uses Helvetica / Times / Courier when it fits WinAnsi, otherwise a system TrueType face (Arial, Times New Roman, Courier New or DejaVu / Liberation). Digital signatures need explicit consent; encrypted files are refused. Files up to 256 MB.
- Bookmarks, attachments and the extra image formats: saving bookmarks or attachments rewrites the file, so digital signatures need explicit consent (`allow_breaking_signatures`), and attaching files breaks PDF/A-1 and PDF/A-2 conformance. Heading detection is a font-size / boldness heuristic (no scanned pages, no rotated pages); rarer destination types (`/FitR`, `/FitB*`) are read as the nearest of top / fit page / fit width / fit height. Files added as attachments are held in memory (≤ 512 MB per request). A multi-page TIFF is built from per-page scratch files on disk, and GIF output is a single frame (no animation).
- Files can be up to 2 GB each. Merge, split, organize, compress, crop, passwords, document info,
  page count, previews, PDF → images and images → PDF stream through temporary files. Page numbers
  / watermark, OCR and Word / Excel conversion still work on the whole file in memory, so they
  accept files up to 256 MB.
- QPDF copies the page data it merges or splits into memory, so merging, page editing and splitting use
  roughly as much RAM as the pages being combined (the largest part when splitting), not the whole
  upload twice over as before. Merging two 500 MB files therefore still needs about 1 GB of free memory.
- Word and Excel conversion don't run OCR themselves: pages without a text layer become images.
  Run **Text recognition (OCR)** first for scanned documents.
- Office → PDF needs LibreOffice on your computer (installed automatically when missing). Layout comes from
  LibreOffice, so complex Word or PowerPoint documents can look slightly different from Microsoft
  Office, and missing fonts are replaced. Excel prints **every sheet** with the page setup stored in the
  spreadsheet (orientation, scaling, print area). Documents are converted one at a time, up to 256 MB
  each; password-protected and macro-enabled files are not supported. LibreOffice installed as a
  Snap or Flatpak may not be able to read Papirus's temporary folder.
- **Redaction** removes text *objects*, image pixels, annotations and form values under the chosen areas. It does not see text that was converted to outlines or is part of a scanned image (there is no text layer to search): draw areas for those, or run OCR first and search the recognised text. Glyphs are cut out of the strings using the font's own widths; for fonts whose strings cannot be split (unreadable or unusual encodings, vertical writing) the whole text run is removed at an approximate position and the report says so (`fallbacks`). Content that lives in Type 3 glyph procedures, tiling patterns, shadings or soft-mask groups is not edited, images that cannot be decoded (JBIG2/JPX without a decoder) are dropped instead of painted, and `/Mask` stencils keep their own shape. Embedded font subsets are not shrunk, so which letters a font contains is not hidden. Digital signatures are invalidated, XFA data is removed, and attachments and JavaScript are always removed. Annotations that touch an area are deleted completely. Matching is lenient on purpose (`i`, `ı`, `I`, `İ` are one letter) and a literal term may wrap onto the next line, but words split by hyphenation are not joined. Redaction loads the whole file, so it accepts files up to 256 MB.
- **Signatures.** A *visual* signature is only a picture: anyone can copy or move it, and it says nothing about who placed it or whether the file changed. Adding one rewrites the file, so signatures the file already carries stop being valid (the tool warns and reports how many); sign digitally last. *Digital* signatures use your own PKCS#12 certificate and are written with pyHanko as an incremental update; a certification signature must be the first signature, and a file locked with "no changes" cannot take another one. Only the key types pyHanko supports (RSA, ECDSA, Ed25519) work, and an expired certificate is refused. **Verification is offline:** *no OCSP/CRL requests are made*, so a certificate that was revoked is only reported as revoked when the PDF itself embeds the revocation data (a DSS dictionary, PAdES B-LT); the report says "revocation not checked (offline)" otherwise. **Trust = the Mozilla root bundle plus the certificates you add yourself**: Mozilla's list covers web (TLS) CAs, not the certificate authorities that issue document-signing certificates (for example Turkey's e-signature providers), so such signatures show as "valid but not trusted" until you add their root or intermediate certificate under Settings → Trusted certificates (a certificate you add is a trust anchor: only add ones from a source you are sure about). Intermediate certificates must be embedded in the signature. The claimed signing time is whatever the signer's computer said; only a trusted timestamp token proves it. Qualified-signature (eIDAS) status is not evaluated. Encrypted PDFs are not signed or verified (remove the password first), and signing and verification load the whole file (256 MB limit).
- Other tools reject password-protected PDFs; remove the password with **Remove password** first.
- **Clean up scan** re-renders only pages that consist of a single large image (and have no text or annotations) and only when deskew or enhancement is on; the image is re-created with PDFium at the chosen resolution, so a scan's own invisible OCR layer is dropped (run OCR again afterwards) and a very old, low-resolution scan is not upscaled beyond its "original" setting. Blank detection ignores a 5 % margin band and clusters smaller than a few pixels on a 50 dpi render; pages that carry only a tiny mark (under about 3 mm) count as blank at medium sensitivity, which is why "report only" and the preview exist. Orientation of scanned pages needs Tesseract with its `osd` data (bundled on Windows; pages with a text layer do not need it), is only applied when its confidence is at least 5, and fails quietly on pages with very little text. Deskew searches ±10° on projection profiles, so pages dominated by photos or tables of diagonal lines may be left alone. The encoded images of all re-rendered pages are held in memory until the file is saved (the source is read page by page from disk); every other page is copied untouched.
- Complex columns, vector drawings and nested tables may not be reproduced exactly in editable conversions.
- **PDF/A** needs Ghostscript 9.55+ on your computer (installed automatically when missing; older versions have known PDF/A and security problems). The built-in check after conversion confirms the PDF/A identification, the sRGB output intent, no encryption and no JavaScript; it is **not** a full PDF/A validation, so use a validator such as veraPDF when compliance matters. Colors are converted to RGB, fonts that cannot be embedded are substituted by Ghostscript (the result reports how many descriptors still lack a font file), transparency is flattened for PDF/A-1b, and interactive elements and attachments may be dropped. Files are converted one at a time.
- **HTML → PDF** needs a Chromium-based browser (112+; the Windows built-in Edge qualifies, otherwise one is installed automatically). Only local files are converted and the browser runs with its network blocked, so remote resources (web fonts, CDN CSS / JS, `http(s)` images) are not loaded: put what the page needs into a ZIP. JavaScript is off by default; with *Run JavaScript* a script still cannot reach the network. The page is served to the browser from a throw-away local web server (127.0.0.1, random port and secret path, running only for that conversion) that exposes nothing but the uploaded HTML / ZIP contents, so a page can only use files inside what you uploaded: `file:///…` images, frames, objects or CSS pointing at other files on your disk (or `../` escapes) do not load. References such as `//host/x` and `\\host\share` are neutralised so that a page cannot reach a network share. Layout is the browser's print layout: use `@media print` and `@page` in your CSS for fine control (paper size, orientation and margins chosen in the tool override the page's own `@page`). A browser installed as a Snap or Flatpak package may not be allowed to read Papirus's temporary folder; use a regular Chrome / Chromium / Edge install. Running as root (some containers) adds `--no-sandbox`, because Chromium refuses to start otherwise.
- **OCR language packs** need an internet connection once per language (see PRIVACY.md); `tessdata_fast` models are smaller and slightly less accurate than the `best` models. At most four languages can be combined per run.
- **Forms.** Only AcroForms are filled; XFA-only (dynamic) forms are refused, and in hybrid forms the XFA data is dropped. JavaScript calculations and formats of the form are not run (values are written as typed), rich-text fields lose their formatting when edited, and fields that need a font Papirus cannot find on the computer fall back to its Latin letters. Saving or flattening re-writes the file, which invalidates existing digital signatures (you must confirm first). Whole file in memory: 256 MB.
- **PDF → PowerPoint** needs no PowerPoint or LibreOffice. *Editable* slides are approximate: text boxes are placed from the PDF's text positions and PowerPoint substitutes fonts it does not have, so lines can wrap or measure a little differently; vector graphics with curves, shadings or form XObjects become a background picture; scanned pages, pages with sideways text and text inside form XObjects become a single picture (the text goes to the notes if requested). Page sizes follow the first page (other sizes are scaled to fit). 256 MB per file.
- **Annotate / Create form.** Text-markup tools need a text layer (run OCR on scans first). Squiggly underline, polygons, replies and moving existing annotations are not offered. New radio / checkbox / signature fields use drawn appearances; the /Helv font of created forms maps Turkish letters through /Differences, other viewers typing characters outside it fall back to their own fonts. Date fields carry only a format hint, no JavaScript; password fields are kept but not editable. Files up to 256 MB.
- **Compare PDFs** compares the text layer: scanned pages without text are only comparable visually, and pairing of text-less pages is by position. Reading order is the content-stream order, so documents re-laid-out into other columns may show changes. Visual comparison renders both versions at 100 dpi, so differences below about a pixel are not seen; it flags re-wrapped text as a visual change. Files up to 256 MB each.
- Unsigned packages show an operating-system warning on first launch.

## 🗺️ Roadmap

Development follows a prioritised plan of 41 items (P0 → P3), tracked in **[ROADMAP.md](ROADMAP.md)**.
Highlights:

- **P0 · Foundation:** password protection and removal, a pikepdf/QPDF processing engine,
  memory-efficient handling of large files, multi-core processing
- **P1 · Core tools:** Word / Excel / PowerPoint → PDF, repair, crop, text / table / image
  extraction, redaction, batch processing, stronger compression
- **P2 · Pro tools:** signatures (visual and certificate-based), PDF/A, compare, forms, scan clean-up,
  downloadable OCR languages
- **P3 · Platform:** HTML → PDF, content editing, annotations, bookmarks, attachments, pipelines and
  presets, more languages, Rust-accelerated hot paths

## ☕ Support the project

Papirus is free and will stay free, with no ads and no tracking. If it saves you time, you can
support its development with a coffee:

<a href="https://buymeacoffee.com/berksemerci"><img src="https://img.shields.io/badge/Buy%20me%20a%20coffee-berksemerci-ffdd00?style=for-the-badge&amp;logo=buymeacoffee&amp;logoColor=black" alt="Buy me a coffee" /></a>

The same link is in the app under **About → Buy me a coffee**.

## 🤝 Contributing

1. Fork the repository and create a branch.
2. Make sure `uv run pytest` and `uv run ruff check src tests scripts` pass.
3. Open a pull request with a clear description.

## 📄 License

[GNU General Public License v3.0](LICENSE). Linux packages include Qt for Python (PySide6), licensed under the LGPL.
