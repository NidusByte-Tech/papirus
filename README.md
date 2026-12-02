<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/brand/pavrelio-logo-dark.svg" />
    <img src="assets/brand/pavrelio-logo.svg" width="360" alt="Pavrelio logo" />
  </picture>

  <h1>Pavrelio</h1>
  <h3>Documents, without limits.</h3>
  <p>A free, open-source, cross-platform document toolkit built for privacy, simplicity and performance.</p>

  <hr width="80%" />

  <p>
    <img src="https://img.shields.io/badge/%3C%2F%3E-Open%20Source-23A692?style=flat-square" alt="Open Source" />
    <img src="https://img.shields.io/badge/%E2%8A%98-Offline-23A692?style=flat-square" alt="Offline" />
    <img src="https://img.shields.io/badge/%F0%9F%9B%A1-Private-23A692?style=flat-square" alt="Private" />
    <img src="https://img.shields.io/badge/%F0%9F%96%A5-Cross--platform-23A692?style=flat-square" alt="Cross-platform" />
  </p>

  <p>
    <a href="https://github.com/berksemerci/pavrelio/releases/latest"><img src="https://img.shields.io/github/v/release/berksemerci/pavrelio?style=flat-square&amp;color=23A692&amp;include_prereleases" alt="Latest release" /></a>
    <a href="https://github.com/berksemerci/pavrelio/actions/workflows/build-executables.yml"><img src="https://github.com/berksemerci/pavrelio/actions/workflows/build-executables.yml/badge.svg" alt="Build status" /></a>
    <img src="https://img.shields.io/badge/platform-Windows%20%7C%20macOS%20%7C%20Linux-182C39?style=flat-square" alt="Windows, macOS, Linux" />
    <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-182C39?style=flat-square" alt="MIT License" /></a>
    <a href="https://buymeacoffee.com/berksemerci"><img src="https://img.shields.io/badge/Buy%20me%20a%20coffee-support-ffdd00?style=flat-square&amp;logo=buymeacoffee&amp;logoColor=black" alt="Buy me a coffee" /></a>
  </p>

  <p><strong>No sign-up · No cloud · No telemetry · Works fully offline</strong></p>
</div>

---

> **Pavrelio is the next generation of [We Hate PDF](https://github.com/berksemerci/we-hate-pdf).**
> It keeps everything that app does, gets a new identity, and grows from a PDF toolbox into a
> complete document toolkit. See the [roadmap](ROADMAP.md) for what is coming.

## 🧭 Principles

| | |
|---|---|
| **Freedom** | Free forever, MIT-licensed, no accounts and no paywalled features. |
| **Privacy** | Every file is processed on your own machine. Nothing is uploaded, nothing is tracked. |
| **Simplicity** | One window, one tool at a time, sensible defaults. |
| **Independence** | Works offline on Windows, macOS and Linux, with every engine bundled. |
| **Performance** | Fast native engines, every CPU core, and large files (up to 2 GB each) streamed through temporary disk files instead of memory. |

## ✨ Features

| Tool | What it does |
|---|---|
| **Merge** | Combine several PDFs into one, ordered by drag and drop (up to 30 files). |
| **Split** | Split every page, every N pages, after chosen pages, or into custom groups. Results are saved as a ZIP. |
| **Organize pages** | Visual editor with page thumbnails: delete, **rotate**, duplicate, reorder, replace pages, and insert pages from other PDFs (up to 10 sources). |
| **Compress** | Resample images at light / balanced / strong levels, using every CPU core on large files. The **Advanced** view adds a JPEG quality slider, a maximum resolution in DPI (images are shrunk by their real size on the page), grayscale, a **lossless-only** mode (object streams, Flate recompression, merging of identical streams, removal of page thumbnails), and optional removal of metadata and of embedded files / JavaScript. A one-line summary shows what was saved where. Text and structure are kept, and the file never gets bigger. |
| **Crop pages** | Trim the margins (top / right / bottom / left in mm, optionally the same on all sides) or **auto-trim the white space** around the content with an optional padding, on all pages or a page range. Rotated pages and existing crop boxes are handled, a live preview outlines the result, and "Cut permanently" also shrinks the page size. Content outside the crop is hidden, not deleted. |
| **Page numbers & watermark** | Page numbers with a choice of position, format (`1`, `1 / 10`, `Page 1`…) and start number; a text watermark with adjustable colour, opacity, size and angle. Full Unicode support. |
| **Document info** | Edit title, author, subject, keywords and creator. |
| **PDF → Word** | Produce a DOCX that either *keeps the layout* (exact page images) or contains *editable* text, tables and images. |
| **PDF → Excel** | Extract detected tables into separate, formatted worksheets. |
| **PDF → Images** | Export pages as PNG or JPG at 72/150/300 DPI; multiple pages are saved as a ZIP. |
| **Images → PDF** | Turn JPG, PNG, WebP, TIFF… images into one ordered PDF with fit-to-image, A4 or Letter pages, orientation and margins. JPEGs are embedded without recompression. |
| **Office → PDF** | Convert Word (`.doc`, `.docx`, `.odt`, `.rtf`), Excel (`.xls`, `.xlsx`, `.ods`, `.csv`) and PowerPoint (`.ppt`, `.pptx`, `.odp`) files to PDF, one file or up to 30 at a time: one PDF, a ZIP of PDFs, or everything **merged** into a single PDF in your order. It uses the **LibreOffice you already have installed**; Pavrelio never bundles or downloads it. If it is missing, the tool tells you how to install it, and **Settings → External programs** lets you point to it. Macro-enabled files (`.docm`, `.xlsm`, `.pptm`) are refused. |
| **Add password** | Encrypt a PDF with AES-256: an open password, an optional owner password, and allow or block printing, copying and editing. |
| **Remove password** | Save an unprotected copy of a PDF you know the password for. |
| **Repair PDF** | Rebuild a damaged PDF (broken cross-reference table, missing or truncated trailer, stray bytes) with QPDF. Pages are kept, a fresh clean file is written, and a short report says what had to be fixed. |
| **Redact sensitive data** | Find text by words, phrases, regular expressions (validated and time-limited) or presets (e-mail, phone `+90`/`05xx…`, **TC kimlik no** with its checksum, **IBAN** with mod 97, card numbers with Luhn, dates) and/or draw areas on the page, review every match, then write a **new file in which the content is really gone**: glyphs are cut out of the text strings, image pixels under the area are painted over in the image data, annotations and form values under it are deleted, and an opaque box is drawn on top. Metadata, bookmarks, structure texts, attachments, scripts, thumbnails and old revisions are cleaned too. The result is read again with pdfplumber, pypdf and an own re-trace before it is handed over; if anything is still extractable you get an error instead of a file. Keep your original. |
| **Extract content** | One tool, three modes: **text** as a UTF-8 TXT with a separator line per page (optionally keeping the layout), **images** as a ZIP of the embedded pictures in their original form (JPEGs untouched, the rest PNG), and **tables** as a ZIP of CSV files that open in Excel with Turkish characters intact. Optional page range. |
| **Text recognition (OCR)** | Add an invisible text layer to scanned PDFs so they can be searched and copied; the look doesn't change. Uses the built-in Tesseract OCR engine (English + Turkish). |
| **Batch processing** | Apply **one tool to up to 200 files at once** (20 GB in total): compress, add or remove a password, repair, crop, page numbers / watermark, document info (with a `{name}` placeholder for the file name), rotate all pages, PDF to images, extract text / images / tables, OCR, and Office to PDF. It runs as a **background job** with a progress bar and per-file results; one bad file never stops the others, a Cancel button stops before the next file, and you get **one ZIP** with all outputs plus a `rapor.txt` / `report.txt` summary. The batch keeps running while you use another tool (a badge in the sidebar shows its progress); one job runs at a time and up to 3 more wait in line. Everything stays in the private temp folder and is deleted when you clear it, when the app closes, or 2 hours after the batch ended. |

**Desktop experience**

- Native window built on the operating system's web engine (Windows: WebView2, macOS: WebKit, Linux: Qt WebEngine)
- Results are saved through the system **Save As** dialog, followed by *Show in folder* / *Open*
- Page thumbnails, light / dark / system theme, drop files anywhere in the window
- Smart output names: `Report.pdf` → `Report-merged.pdf`, `Report.docx` …
- "Open with" support: `pavrelio file.pdf` or the Linux desktop entry loads files straight away
- **Settings window** (`Ctrl/⌘ + ,`): theme, interface language and update checks in one place, ready for more system preferences
- **English and Turkish interface**; error messages and output file names follow the selected language
- **Update notifications:** when a new version is released, a download link appears in the sidebar;
  you can also check by hand under **Settings → Updates**

**Keyboard shortcuts**

| Shortcut | Action |
|---|---|
| `Ctrl/⌘ + O` | Choose files |
| `Ctrl/⌘ + Enter` | Run the selected tool |
| `Ctrl/⌘ + 1…9` | Switch between tools |
| `Ctrl/⌘ + ,` | Open settings |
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
- The only network request is the optional update check: it reads the latest version number from
  GitHub and sends no documents or personal data. Turn it off under **Settings → Updates**.
  Details: [Privacy Policy](PRIVACY.md)
- Every package ships the licenses of all bundled third-party software
  ([THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)); the app lists them, with links, under
  **About → Open source software**

## 📦 Download and install

Ready-to-use packages are on the [GitHub Releases](https://github.com/berksemerci/pavrelio/releases/latest)
page. Python is not required.

| Platform | File | Notes |
|---|---|---|
| 🪟 Windows 10/11 (x64) | `Pavrelio-<version>-windows-x64-setup.exe` | Installer; no admin rights needed |
| 🪟 Windows (portable) | `Pavrelio-<version>-windows-x64-portable.zip` | No installation |
| 🍎 macOS 14+ Apple Silicon | `Pavrelio-<version>-macos-arm64.dmg` | M1–M4 |
| 🍎 macOS 15+ Intel | `Pavrelio-<version>-macos-x86_64.dmg` | Intel Macs |
| 🐧 Linux x86_64 | `Pavrelio-<version>-linux-x86_64.AppImage` | Runs on most distributions |
| 🐧 Linux x86_64 | `Pavrelio-<version>-linux-x86_64.tar.gz` | Run from the extracted folder |

Every release includes a `SHA256SUMS.txt` file.

### Windows

Run the installer. While packages are unsigned, SmartScreen may show *"Windows protected your PC"*:
choose **More info → Run anyway**. The app uses the Microsoft Edge WebView2 runtime that ships with
Windows 10/11; if it is missing, the installer offers the download page.

### Text recognition (OCR)

The Tesseract OCR engine and its English + Turkish language data are **included in every package**
(Windows, macOS, Linux), so there is nothing extra to install.

Only when running from source (`uv run pavrelio`) does Tesseract need to be installed on the system:

```bash
winget install UB-Mannheim.TesseractOCR                   # Windows
brew install tesseract tesseract-lang                     # macOS
sudo apt install tesseract-ocr tesseract-ocr-tur          # Ubuntu / Debian
```

To use a different Tesseract binary, set the `PAVRELIO_TESSERACT=/path/to/tesseract` environment variable.

### macOS

Open the `.dmg` and drag **Pavrelio** into *Applications*. For builds that are not notarized,
right-click the app and choose **Open** the first time, or run:

```bash
xattr -dr com.apple.quarantine "/Applications/Pavrelio.app"
```

### Linux

```bash
chmod +x Pavrelio-*-linux-x86_64.AppImage
./Pavrelio-*-linux-x86_64.AppImage
```

AppImages need FUSE 2 (Ubuntu 22.04+: `sudo apt install libfuse2`). Without FUSE, run it with the
`APPIMAGE_EXTRACT_AND_RUN=1` environment variable.

## 🧰 Running from source

Requirements: Python **3.11+**; the recommended package manager is [`uv`](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/berksemerci/pavrelio.git
cd pavrelio
uv sync --extra dev
uv run pavrelio
```

With `pip`:

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
pavrelio
```

| Command | Description |
|---|---|
| `pavrelio` | Opens the desktop window (falls back to the browser if no webview is available) |
| `pavrelio a.pdf b.pdf` | Loads files on start-up |
| `pavrelio --browser` | Opens in the default browser |
| `pavrelio --no-browser` | Starts the local API only |
| `pavrelio --port 9000` | Preferred port (the next free one is used if it is taken) |
| `pavrelio --version` | Prints the version |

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

`.github/workflows/build-executables.yml` runs the tests on three operating systems for every push
and pull request, then builds and smoke-tests the Windows x64, macOS Apple Silicon, macOS Intel and
Linux x86_64 packages. The smoke tests remove the system Tesseract to prove each package uses its
own OCR engine. Pushing a `v*` tag publishes all packages and `SHA256SUMS.txt` as a GitHub Release:

```bash
# bump __version__ in src/pavrelio/__init__.py first
git tag v1.2.0
git push origin v1.2.0
```

### Code signing (optional)

Unsigned packages work, but Windows SmartScreen and macOS Gatekeeper show a warning on first launch.
Signing is already wired up: as soon as you add the certificates under **Settings → Secrets and
variables → Actions**, the workflow signs the packages automatically. Without secrets, macOS packages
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
schema is served at `/openapi.json`. Send `X-Lang: en` to get error messages and file names in
English (Turkish is the default).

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
| `POST` | `/api/compress` | `file`, `level`, optional `quality` (30-95), `dpi` (`72`/`96`/`150`/`200`/`300`/`original`), `grayscale`, `lossless`, `strip_metadata`, `strip_extras` | `level` (`light`, `balanced`, `strong`) alone is the simple preset. Any advanced field switches to the advanced path (real-size DPI downsampling, structure clean-up). The `X-Pavrelio-Compress` header carries a JSON breakdown (`images`: `recompressed`, `downsampled`, `skipped`, `saved_bytes`; `structure_saved_bytes`, `merged_streams`, `lossless`, `unchanged`) |
| `POST` | `/api/crop` | `file`, `mode` (`margins`/`auto`), `top`, `right`, `bottom`, `left` (mm, 0-200), `padding` (mm), `pages`, `permanent` | Sets each page's crop box (media box too with `permanent`); header `X-Pavrelio-Crop` = JSON `pages`, `cropped`, `skipped` |
| `POST` | `/api/crop/preview` | `document_id`, `page`, `padding` | Auto-trim preview for one registered page: its size and the margins (points, displayed sides) that would be cut |
| `GET` | `/api/documents/{id}/pages/{n}/geometry` | — | Displayed size (points) and rotation of a page, for the crop overlay |
| `POST` | `/api/stamp` | `file`, `page_numbers`, `watermark`, … | Page numbers and watermark |
| `POST` | `/api/metadata` | `file`, `title`, `author`, `subject`, `keywords`, `creator` | Writes document info |
| `POST` | `/api/convert/word` | `file`, `mode` | `fidelity` or `editable` DOCX |
| `POST` | `/api/convert/excel` | `file` | Tables to XLSX |
| `POST` | `/api/convert/images` | `file`, `format`, `dpi`, `pages` | Pages as PNG/JPG (ZIP for several pages) |
| `POST` | `/api/images-to-pdf` | `files`, `page_size`, `orientation`, `margin` | PDF from images |
| `POST` | `/api/convert/office` | `files`, `merge` | Word / Excel / PowerPoint / OpenDocument / RTF / CSV to PDF with the installed LibreOffice: a PDF for one file, a ZIP of PDFs for several, one PDF with `merge=true` (max 30 files, 256 MB each) |
| `GET` | `/api/office/status?refresh=` | — | LibreOffice status: `available`, `version`, `path`, `source` (`settings`, `env` or `auto`) |
| `GET` | `/api/settings/office` | — | Same status plus `configured_path` (the path saved in Settings) |
| `POST` | `/api/settings/office` | `path` | Saves the path of `soffice` after checking that it runs (empty clears it and goes back to auto-detection) |
| `POST` | `/api/ocr` | `file`, `languages`, `mode` | Searchable PDF (`tur+eng`, `skip-text`/`all`) |
| `POST` | `/api/repair` | `file` | Rebuilt PDF; the `X-Pavrelio-Repair` header carries a JSON report (`pages`, `recovered`, `warning_count`, `warnings`) |
| `POST` | `/api/extract` | `file`, `mode`, `layout`, `pages` | `mode` is `text` (TXT), `images` (ZIP) or `tables` (ZIP of CSV); `layout` keeps the page layout (text only); `pages` e.g. `1-3,5` |
| `POST` | `/api/redact/preview` | `file` or `document_id`, `terms` (one per line), `case_insensitive` (default on), `whole_word`, `regex`, `presets` (`email,phone,tckn,iban,card,date`), `pages` | Finds matches on the text layer without changing anything: `matches` (`id`, `page`, `kind`, `text`, masked `preview`, `boxes`), `truncated`, and `warnings` for pages where pdfplumber sees text the search could not locate. Boxes are **displayed points**: origin at the top left of the visible page (CropBox clipped to MediaBox, after `/Rotate`), y down; the same system as `/geometry`. User regular expressions run in a separate process that is killed after 5 s |
| `POST` | `/api/redact` | `file`, `boxes` (JSON `[{page, x0, y0, x1, y1}]` or `[page, x0, y0, x1, y1]` in displayed points; `page` may be `"all"`), optional `terms` (JSON `[{page, text}]`: the kept matches, used to clean bookmarks etc. and to verify), `fill` (`black`/`white`), `label`, `strip_metadata` (default `true`) | Permanently removes the content under the boxes and verifies the result; header `X-Pavrelio-Redact` = JSON `pages`, `text_items`, `glyphs`, `images`, `images_dropped`, `annotations`, `bookmarks`, `fallbacks`, `fallback_kinds`, `verified`, `checks`. 422 and no file if verification fails. Files up to 256 MB |
| `POST` | `/api/protect` | `file`, `user_password`, `owner_password`, `allow_print`, `allow_copy`, `allow_modify` | AES-256 encrypted PDF |
| `POST` | `/api/unlock` | `file`, `password` | Unprotected copy of an encrypted PDF |
| `POST` | `/api/batch` | `files` (max 200, 20 GB total), `operation` (`compress`, `protect`, `unlock`, `repair`, `crop`, `stamp`, `metadata`, `rotate`, `images`, `extract`, `ocr`, `office`), `options` (JSON object with the field names of the matching single-file endpoint, e.g. `{"level":"strong"}`; `rotate` takes `angle` 90/180/270; `metadata` only sets the non-empty fields and replaces `{name}` with the file name) | Queues a background job and answers at once with `{job_id}`. One job runs at a time; more than 3 waiting jobs are refused (422). A file the operation cannot accept (wrong type, too large) becomes a failed item, the rest still run |
| `GET` | `/api/batch/{job_id}` | — | `{state: queued\|running\|done\|cancelled\|failed, total, done, failed, current, items: [{name, state, error?, output_name?, size?}], result_name}`; `done` counts processed files (including failed ones), item `state` is `queued`, `running`, `done`, `failed` or `cancelled`, errors are localized (`X-Lang`) |
| `POST` | `/api/batch/{job_id}/cancel` | — | Stops before the next file (a file already being processed is finished); the result ZIP then holds the finished outputs |
| `GET` | `/api/batch/{job_id}/result` | — | ZIP of all outputs plus `rapor.txt` / `report.txt` (named `toplu-<islem>.zip` / `batch-<operation>.zip`); 422 while the job is still running. In the desktop app it goes through the native save dialog like every other result |
| `DELETE` | `/api/batch/{job_id}` | — | Deletes the job and its temp files (also done 2 h after it ended and when the app exits) |
| `GET` | `/api/ocr/status` | — | Tesseract status and installed languages |
| `GET` | `/api/update-check` | — | Compares with the latest GitHub release |

```bash
pavrelio --no-browser --port 8000 &
curl -X POST http://127.0.0.1:8000/api/merge \
  -F "files=@first.pdf" -F "files=@second.pdf" -o merged.pdf
```

## 🗃️ Project layout

```text
pavrelio/
├── .github/workflows/build-executables.yml  # Tests, 4 platform builds, releases
├── assets/                                  # App icons (ICO, ICNS, PNG)
│   └── brand/                               # Logo, symbol and app icon (SVG + PNG)
├── packaging/
│   ├── windows/installer.iss                # Inno Setup installer
│   └── linux/                               # AppImage AppRun and .desktop entry
├── scripts/
│   ├── build.py                             # Per-platform build + packaging
│   ├── launcher.py                          # PyInstaller entry point
│   └── generate_app_icons.py                # Generates app icons from the brand icon
├── src/pavrelio/
│   ├── static/                              # Interface (HTML, CSS, JS, translations)
│   ├── __main__.py                          # Command line and start-up modes
│   ├── desktop.py                           # Native window and save-dialog bridge
│   ├── app.py                               # FastAPI endpoints
│   ├── engine.py                            # pikepdf/QPDF engine: open, save, page assembly
│   ├── workers.py                           # Shared multi-core worker pool
│   ├── parallel_tasks.py                    # Per-page tasks run in worker processes
│   ├── pdf_service.py                       # Merge, split, organize
│   ├── compress_service.py                  # Compression: images, DPI, structure clean-up
│   ├── crop_service.py                      # Crop pages: margins and auto-trim
│   ├── batch_service.py                     # Batch processing: operation registry, background jobs, result ZIP
│   ├── redact_service.py                    # Redaction: boxes, document clean-up, verification
│   ├── redact_engine.py                     # Redaction: content-stream surgery, glyph and image removal
│   ├── redact_search.py                     # Redaction: terms, presets, validators, safe regex
│   ├── conversion_service.py                # Word and Excel conversion
│   ├── tools_service.py                     # Numbers, watermark, metadata, image conversion
│   ├── security_service.py                  # Add and remove PDF passwords
│   ├── ocr.py                               # Searchable PDFs with Tesseract
│   ├── preview.py                           # Page thumbnails (PDFium)
│   ├── updates.py                           # GitHub release check
│   ├── i18n.py                              # English API messages
│   ├── fonts.py                             # Unicode font lookup for stamps
│   ├── spool.py                             # Large-file spooling: RAM below 64 MB, private temp files above
│   ├── store.py                             # Size-limited store for previews and saved results
│   ├── ranges.py                            # Page range parsing
│   └── errors.py                            # User-safe error type
├── tests/
├── pyproject.toml
└── pavrelio.spec                            # PyInstaller recipe (Windows/macOS/Linux)
```

## 🧪 Development

```bash
uv sync --extra dev
uv run pytest                      # tests
uv run ruff check src tests scripts
node --check src/pavrelio/static/app.js
uv run pavrelio --browser       # inspect the UI with browser dev tools
```

| Layer | Technology |
|---|---|
| Desktop window | pywebview (WebView2 / WebKit / Qt WebEngine) |
| Local API | FastAPI, Uvicorn |
| PDF engine | pikepdf / QPDF (structure, passwords, repair-tolerant reading) |
| PDF reading/writing | pypdf, pdfplumber |
| Page rendering | pypdfium2, Pillow |
| Numbers, watermark, images → PDF | ReportLab |
| Text recognition | Tesseract OCR (Apache 2.0, bundled) |
| Office → PDF | Your own LibreOffice installation (MPL 2.0; used if present, not distributed with Pavrelio) |
| Word / Excel | python-docx, openpyxl |
| Packaging | PyInstaller, Inno Setup, hdiutil, appimagetool |

## ⚠️ Known limitations

- Files can be up to 2 GB each. Merge, split, organize, compress, crop, passwords, document info,
  page count, previews, PDF → images and images → PDF stream through temporary files. Page numbers
  / watermark, OCR and Word / Excel conversion still work on the whole file in memory, so they
  accept files up to 256 MB.
- QPDF copies the page data it merges or splits into memory, so merging, page editing and splitting use
  roughly as much RAM as the pages being combined (the largest part when splitting), not the whole
  upload twice over as before. Merging two 500 MB files therefore still needs about 1 GB of free memory.
- Word and Excel conversion don't run OCR themselves: pages without a text layer become images.
  Run **Text recognition (OCR)** first for scanned documents.
- Office → PDF needs LibreOffice installed on your computer (it is not included). Layout comes from
  LibreOffice, so complex Word or PowerPoint documents can look slightly different from Microsoft
  Office, and missing fonts are replaced. Excel prints **every sheet** with the page setup stored in the
  spreadsheet (orientation, scaling, print area). Documents are converted one at a time, up to 256 MB
  each; password-protected and macro-enabled files are not supported. LibreOffice installed as a
  Snap or Flatpak may not be able to read Pavrelio's temporary folder.
- **Redaction** removes text *objects*, image pixels, annotations and form values under the chosen areas. It does not see text that was converted to outlines or is part of a scanned image (there is no text layer to search): draw areas for those, or run OCR first and search the recognised text. Glyphs are cut out of the strings using the font's own widths; for fonts whose strings cannot be split (unreadable or unusual encodings, vertical writing) the whole text run is removed at an approximate position and the report says so (`fallbacks`). Content that lives in Type 3 glyph procedures, tiling patterns, shadings or soft-mask groups is not edited, images that cannot be decoded (JBIG2/JPX without a decoder) are dropped instead of painted, and `/Mask` stencils keep their own shape. Embedded font subsets are not shrunk, so which letters a font contains is not hidden. Digital signatures are invalidated, XFA data is removed, and attachments and JavaScript are always removed. Annotations that touch an area are deleted completely. Matching is lenient on purpose (`i`, `ı`, `I`, `İ` are one letter) and a literal term may wrap onto the next line, but words split by hyphenation are not joined. Redaction loads the whole file, so it accepts files up to 256 MB.
- Other tools reject password-protected PDFs; remove the password with **Remove password** first.
- Complex columns, vector drawings and nested tables may not be reproduced exactly in editable conversions.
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

Pavrelio is free and will stay free, with no ads and no tracking. If it saves you time, you can
support its development with a coffee:

<a href="https://buymeacoffee.com/berksemerci"><img src="https://img.shields.io/badge/Buy%20me%20a%20coffee-berksemerci-ffdd00?style=for-the-badge&amp;logo=buymeacoffee&amp;logoColor=black" alt="Buy me a coffee" /></a>

The same link is in the app under **About → Buy me a coffee**.

## 🤝 Contributing

1. Fork the repository and create a branch.
2. Make sure `uv run pytest` and `uv run ruff check src tests scripts` pass.
3. Open a pull request with a clear description.

## 📄 License

[MIT](LICENSE). Linux packages include Qt for Python (PySide6), licensed under the LGPL.
