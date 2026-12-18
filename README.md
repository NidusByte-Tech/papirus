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
| **Clean up scan** | One tool for scanned documents with four independent steps. **Blank pages** are found on a low-resolution render (page margins and isolated specks are ignored; low / medium / high sensitivity) and removed, or only listed; pages with text or annotations are never blank, and the analysis preview shows thumbnails so single pages can be kept. **Auto orientation** reads the page's own text layer, or runs Tesseract OSD on image-only pages, and turns sideways / upside-down pages with a lossless `/Rotate`. **Deskew** measures the tilt (±10°, projection profile, about 0.1° resolution) of image-only pages and straightens them. **Enhance** whitens the paper, stretches the levels, removes speckles and saves Color / Grayscale (JPEG) or **black & white** (1-bit CCITT G4, far smaller) at 150 / 200 / 300 dpi or the original resolution. Pages with text or drawings are never turned into images; mixed documents work page by page. |
| **Fill form & flatten** | Fill in the AcroForm fields of a PDF: text, multi-line text, checkboxes, radio groups, drop-downs and list boxes, with maximum length, read-only and **required** validation. Fields are edited in a side list (grouped by page, "show on page") and as inputs placed over the page preview. Real appearance streams are written (not just `NeedAppearances`), and text the field's font cannot draw (Turkish ğ ş ı İ …) gets an embedded Unicode font. **Flatten** merges the fields into the page content (rotated pages and appearance matrices are handled), alone or while saving; optionally every other annotation too. Files with digital signatures are only changed after you confirm that the signatures will become invalid. XFA-only forms are detected and refused; in hybrid forms the AcroForm is used and the XFA data removed. |
| **Page numbers & watermark** | Page numbers with a choice of position, format (`1`, `1 / 10`, `Page 1`…) and start number; a text watermark with adjustable colour, opacity, size and angle. Full Unicode support. |
| **Document info** | Edit title, author, subject, keywords and creator. |
| **PDF → Word** | Produce a DOCX that either *keeps the layout* (exact page images) or contains *editable* text, tables and images. |
| **PDF → Excel** | Extract detected tables into separate, formatted worksheets. |
| **PDF → PowerPoint** | A slide per page, with the page's proportions: **Keep layout** (a full-slide picture at 100 / 150 / 200 dpi) or **Editable** (text boxes with font family, size, bold / italic and colour, pictures at their position, simple rectangles and lines as shapes, everything else as a background picture behind the text). Optional page range and the page text as speaker notes. |
| **PDF → Images** | Export pages as PNG, JPG, **WebP** (lossy quality or lossless), **TIFF** (LZW / Deflate / JPEG / none, CCITT G4 for 1-bit pages, single files or **one multi-page TIFF** written page by page), **BMP** or **GIF** (palette) at 72–300 DPI, in colour, greyscale or 1-bit black and white (with a threshold); multiple pages are saved as a ZIP. |
| **Bookmarks** | Edit the outline: a tree with drag-and-drop reordering and nesting (plus indent / outdent buttons and Alt + arrow keys), inline rename, add from a page-thumbnail picker, delete, target page and view (page top, fit page, fit width), bold / italic / colour, expand / collapse. **Generate from headings** (font size and boldness, 2–4 levels, you review the proposal first) or from page numbers (every N pages); **Delete all**; option to show the bookmarks panel on open. Named destinations and `/GoTo` actions are resolved, URI actions are kept. Batch: create from headings, remove. |
| **Attachments** | List the files embedded in a PDF (name tree and file-attachment annotations): size, type, dates, description, relationship, MD5. Extract one or all (ZIP), delete, rename, and attach new files (up to 50, 100 MB each) with a description and a PDF/A-3 `/AFRelationship` (also listed in `/AF`). Names are sanitised, risky types (`.exe`, `.js`, `.bat` …) are flagged and need a second click, and attachments are never opened or run. Batch: remove all. |
| **Images → PDF** | Turn JPG, PNG, WebP, TIFF (every frame of a multi-page TIFF becomes a page), BMP and GIF (first frame) images into one ordered PDF with fit-to-image, A4 or Letter pages, orientation and margins. JPEGs are embedded without recompression. |
| **Office → PDF** | Convert Word (`.doc`, `.docx`, `.odt`, `.rtf`), Excel (`.xls`, `.xlsx`, `.ods`, `.csv`) and PowerPoint (`.ppt`, `.pptx`, `.odp`) files to PDF, one file or up to 30 at a time: one PDF, a ZIP of PDFs, or everything **merged** into a single PDF in your order. It uses the **LibreOffice you already have installed**; Pavrelio never bundles or downloads it. If it is missing, the tool tells you how to install it, and **Settings → External programs** lets you point to it. Macro-enabled files (`.docm`, `.xlsm`, `.pptm`) are refused. |
| **HTML → PDF** | Convert local web pages to PDF: one or more `.html` / `.htm` files, or a **`.zip` holding a page and its local assets** (CSS, images, fonts; up to 30 inputs). Choose paper (A4, Letter, A3, Legal), orientation, margins (none / narrow / normal), scale and whether backgrounds are printed; the result is a PDF, a ZIP of PDFs, or one **merged** PDF. It uses the **Edge, Chrome or Chromium you already have installed** (version 112+; Edge ships with Windows) in headless mode with a throw-away profile; Pavrelio never bundles or downloads a browser. **Only local files are converted: the network is blocked**, so web fonts, CDN stylesheets and `http(s)` images do not load. JavaScript is off unless you turn on *Run JavaScript* (for local pages that build their content with scripts; still offline). A ZIP with several pages asks which one to convert. **Settings → External programs** lets you point to a browser. |
| **Add password** | Encrypt a PDF with AES-256: an open password, an optional owner password, and allow or block printing, copying and editing. |
| **Remove password** | Save an unprotected copy of a PDF you know the password for. |
| **Repair PDF** | Rebuild a damaged PDF (broken cross-reference table, missing or truncated trailer, stray bytes) with QPDF. Pages are kept, a fresh clean file is written, and a short report says what had to be fixed. |
| **Redact sensitive data** | Find text by words, phrases, regular expressions (validated and time-limited) or presets (e-mail, phone `+90`/`05xx…`, **TC kimlik no** with its checksum, **IBAN** with mod 97, card numbers with Luhn, dates) and/or draw areas on the page, review every match, then write a **new file in which the content is really gone**: glyphs are cut out of the text strings, image pixels under the area are painted over in the image data, annotations and form values under it are deleted, and an opaque box is drawn on top. Metadata, bookmarks, structure texts, attachments, scripts, thumbnails and old revisions are cleaned too. The result is read again with pdfplumber, pypdf and an own re-trace before it is handed over; if anything is still extractable you get an error instead of a file. Keep your original. |
| **Add signature** | Make a signature by **drawing** it (mouse, touch or pen: smooth strokes, pressure-aware width, colour, undo / clear), by **typing** your name in a slanted Unicode system font, or by **uploading** a photo or scan (the paper becomes transparent, margins are trimmed), optionally with a name and date caption. Click the page preview to place it, drag to move, drag the corner to resize; place several, on this page, on all pages or on chosen pages. The signature is stamped as an image with transparency; rotated pages and crop boxes are handled. **This is a picture, not a cryptographic signature:** it proves nothing about who placed it or whether the file changed afterwards. |
| **Digital signature** | Sign with your own certificate (a **PKCS#12** `.p12` / `.pfx` file and its password) using [pyHanko](https://github.com/MatthiasValvekens/pyHanko): an **approval signature** (default) or a **certification signature** with a DocMDP permission level (no changes / form filling / form filling and annotations), profile **PAdES B-B** (SHA-256), with reason, location and contact. The signature can be invisible or a visible box (your signature picture or a text box with signer name and date) placed on a page. It is written as an **incremental update**: the original bytes are untouched and signatures the file already carries stay valid. An optional **RFC 3161 timestamp** (PAdES B-T) from a server you enter is off by default; it is the only network request this tool can make. The certificate file and password are used in memory only, never stored or logged, and cleared from the screen after use. Encrypted PDFs are refused; files up to 256 MB. |
| **Verify signatures** | Checks every signature of a PDF **offline** and shows one card each: signer and issuer, the claimed signing time (and the timestamp time if there is one), **integrity** (does the signed content still match), **coverage** (the whole file, or a revision followed by later changes, and whether those changes are allowed by the signature's DocMDP level), approval or certification, and **trust** (the certificate chain must reach a root in the trust store). Each signature ends in a verdict: ✅ valid and trusted, ⚠️ valid but not trusted (self-signed, unknown issuer, expired), ❌ modified or invalid. The trust store is the **Mozilla root bundle** (certifi) plus the certificates you import under Settings → Trusted certificates. The report can be saved as JSON. |
| **Extract content** | One tool, three modes: **text** as a UTF-8 TXT with a separator line per page (optionally keeping the layout), **images** as a ZIP of the embedded pictures in their original form (JPEGs untouched, the rest PNG), and **tables** as a ZIP of CSV files that open in Excel with Turkish characters intact. Optional page range. |
| **Annotate** | A page editor with zoom and undo: highlight / underline / strike out text (drag over words), sticky notes, text boxes, freehand pen, rectangles, ellipses, lines, arrows and stamps, saved as real PDF annotations with appearance streams so every viewer shows them alike (Turkish text included, rotated and cropped pages handled). Existing annotations are listed, can be deleted and their comments edited; optionally burn them into the page. |
| **Edit content** | Add text boxes (Turkish included, real selectable text), PNG / JPEG images (transparency kept) and rectangles, ellipses and lines; click an existing text line and retype it; delete text lines, images and vector drawings. Deleted and replaced original content is removed from the file, not covered. A replaced line keeps its font when the font already has the new letters ("in place"), otherwise it is rewritten with a close-matching system font and the result says so. The output is verified before it is offered. |
| **Create form** | Draw text, multi-line, date, checkbox, radio-group, drop-down, list and signature fields on the page editor; set name, tooltip, required, read-only, default value and colours. Existing fields can be moved, edited or deleted. The result is a standard AcroForm that the Fill form tool and other viewers fill. |
| **Compare PDFs** | Compares two versions: **text** (word-level diff over the whole document, so re-wrapped or re-paginated text is not a change; changed words get boxes on both pages), **visual** (pages rendered at 100 dpi and compared pixel by pixel with a sensitivity setting, differences grouped into regions) or both. Pages added or removed are detected. The result shows both pages side by side (red deleted, green inserted, yellow visual) with a clickable list of changes, and a **report PDF** (the new document with highlights, after a summary page). |
| **Text recognition (OCR)** | Add an invisible text layer to scanned PDFs so they can be searched and copied; the look doesn't change. Uses the built-in Tesseract OCR engine (English + Turkish). |
| **Convert to PDF/A** | Turn a PDF into an archival **PDF/A-2b** (default), **PDF/A-3b** or **PDF/A-1b** with the **Ghostscript you already have installed** (9.55 or newer; AGPL, so Pavrelio never bundles or downloads it; **Settings → External programs** lets you point to it). Colors become sRGB with an embedded output intent, fonts are embedded, JavaScript and encryption are removed. Afterwards a quick self-check confirms the PDF/A markers, the output intent, no encryption and no JavaScript; it is **not** a full validation (use veraPDF for that). Also available as a batch operation. Nothing is uploaded. |
| **OCR language packs** | Besides the bundled English and Turkish, **Settings → OCR languages** lists about 40 more languages (Arabic, German, French, Russian, Chinese, Japanese, …). A language is downloaded **only when you click it**, from the official `tesseract-ocr/tessdata_fast` repository at a pinned commit, verified against a SHA-256 checksum built into the app, and kept in your data folder; it can be removed again. The OCR tool shows installed languages automatically. |
| **Batch processing** | Apply **one tool to up to 200 files at once** (20 GB in total): compress, add or remove a password, repair, crop, clean up scans, page numbers / watermark, document info (with a `{name}` placeholder for the file name), rotate all pages, PDF to images, extract text / images / tables, OCR, and Office to PDF. It runs as a **background job** with a progress bar and per-file results; one bad file never stops the others, a Cancel button stops before the next file, and you get **one ZIP** with all outputs plus a `rapor.txt` / `report.txt` summary. The batch keeps running while you use another tool (a badge in the sidebar shows its progress); one job runs at a time and up to 3 more wait in line. Everything stays in the private temp folder and is deleted when you clear it, when the app closes, or 2 hours after the batch ended. |
| **Workflows** | Chain batch operations into a **workflow** (up to 12 steps), e.g. *Repair → Compress → Page numbers → Add password*: each step's output is the next step's input, per file, and you get one ZIP as with a single batch operation. Pick an operation, set its options and add it as a step; reorder or remove steps. Office / HTML → PDF can only be the first step, and steps that do not produce a PDF (PDF → images, extract, PowerPoint) only the last. Workflows can be **saved** on this computer and **exported / imported as JSON** to share; passwords are never saved or exported (you type them on the step). A step that has nothing to do for a file (no form to flatten, no attachments, not encrypted, no headings for bookmarks) passes the file on unchanged. |
| **Ready-made presets** | One-click workflows in the batch tool: *Shrink for e-mail*, *Prepare for sharing* (flatten, remove attachments / scripts / properties, compress), *Prepare for archiving (PDF/A)*, *Make scans searchable* (straighten, rotate, drop blank pages, OCR, compress), *Text from scans*, *Archive Office documents*, *Distribute as confidential* (watermark, page numbers, password), *Prepare for printing*, *Images for the web* and *Convert to editable slides*. A preset loads into the workflow editor, so its steps can still be changed; presets whose engine (Tesseract, LibreOffice, Ghostscript) is missing are shown disabled with the reason. |

**Desktop experience**

- Native window built on the operating system's web engine (Windows: WebView2, macOS: WebKit, Linux: Qt WebEngine)
- Results are saved through the system **Save As** dialog, followed by *Show in folder* / *Open*
- Page thumbnails, light / dark / system theme, drop files anywhere in the window
- Smart output names: `Report.pdf` → `Report-merged.pdf`, `Report.docx` …
- "Open with" support: `pavrelio file.pdf` or the Linux desktop entry loads files straight away
- **Settings window** (`Ctrl/⌘ + ,`): theme, interface language and update checks in one place, ready for more system preferences
- **Turkish, English and German interface**; error messages and output file names follow the selected language.
  More languages come as **language packs** (Settings → Language packs): import a `.json` pack, or
  download the translation template, translate it and import it. Texts a pack lacks are shown in English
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

Requirements: Python **3.12+**; the recommended package manager is [`uv`](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/berksemerci/pavrelio.git
cd pavrelio
uv sync --extra dev
uv run pavrelio
```

Optional: `uv sync --extra dev --extra native` also builds the Rust accelerators in `native/`
(needs a [Rust toolchain](https://rustup.rs)); without them PDF comparison uses a slower
pure-Python diff. Release packages always include them.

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
| `POST` | `/api/compress` | `file`, `level`, optional `quality` (30-95), `dpi` (`72`/`96`/`150`/`200`/`300`/`original`), `grayscale`, `lossless`, `strip_metadata`, `strip_extras` | `level` (`light`, `balanced`, `strong`) alone is the simple preset. Any advanced field switches to the advanced path (real-size DPI downsampling, structure clean-up). The `X-Pavrelio-Compress` header carries a JSON breakdown (`images`: `recompressed`, `downsampled`, `skipped`, `saved_bytes`; `structure_saved_bytes`, `merged_streams`, `lossless`, `unchanged`) |
| `POST` | `/api/crop` | `file`, `mode` (`margins`/`auto`), `top`, `right`, `bottom`, `left` (mm, 0-200), `padding` (mm), `pages`, `permanent` | Sets each page's crop box (media box too with `permanent`); header `X-Pavrelio-Crop` = JSON `pages`, `cropped`, `skipped` |
| `POST` | `/api/crop/preview` | `document_id`, `page`, `padding` | Auto-trim preview for one registered page: its size and the margins (points, displayed sides) that would be cut |
| `GET` | `/api/documents/{id}/pages/{n}/geometry` | — | Displayed size (points) and rotation of a page, for the crop overlay |
| `POST` | `/api/scan/analyze` | `document_id` or `file`, `blank_sensitivity` (`low`/`medium`/`high`), `auto_rotate`, `deskew`, `orient_confidence` | Detections per page without changing anything: `pages[]` with `page`, `kind` (`scan`/`text`/`vector`/`empty`), `blank` and `ink_percent`, `orientation` (`angle`, `confidence`, `source` `text`/`ocr`, `apply`), `skew` (degrees, positive = counter-clockwise) and `deskew`; plus `blank` (page numbers) and `tesseract` |
| `POST` | `/api/scan/clean` | `file`, `remove_blank`, `blank_sensitivity`, `blank_report_only`, `auto_rotate`, `deskew`, `enhance`, `mode` (`color`/`gray`/`bw`), `dpi` (`150`/`200`/`300`/`original`), optional `orient_confidence` (default 5), `despeckle` (default on), `sharpen`, `keep_pages` (blank candidates to keep) | Runs the selected steps page by page and returns the PDF (`…-iyilestirilmis.pdf` / `…-cleaned.pdf`); header `X-Pavrelio-Scan` = JSON `pages`, `blank`, `removed`, `rotated` (`[page, degrees, source]`), `deskewed` (`[page, degrees]`), `enhanced`, `rasterized`, `mode`, `dpi`, `tesseract`, `failed` (lists are capped at 200 entries, with `*_count` totals) |
| `POST` | `/api/stamp` | `file`, `page_numbers`, `watermark`, … | Page numbers and watermark |
| `POST` | `/api/metadata` | `file`, `title`, `author`, `subject`, `keywords`, `creator` | Writes document info |
| `POST` | `/api/convert/word` | `file`, `mode` | `fidelity` or `editable` DOCX |
| `POST` | `/api/convert/excel` | `file` | Tables to XLSX |
| `POST` | `/api/convert/powerpoint` | `file`, `mode` (`fidelity` \| `editable`), `dpi` (`72`/`100`/`150`/`200`/`300`), `pages`, `notes` | PDF to PPTX, a slide per page (named `<name>.pptx`) |
| `POST` | `/api/convert/images` | `file`, `format` (`png`, `jpg`, `webp`, `tiff`, `bmp`, `gif`), `dpi`, `pages`, `quality` (1–100, 0 = default), `lossless` (WebP), `compression` (TIFF: `lzw`, `deflate`, `jpeg`, `none`; 1-bit pages use CCITT G4), `multipage` (TIFF: one file), `color_mode` (`color`, `gray`, `bw`), `threshold` (1–255, for `bw`) | Pages as one image or a ZIP (`…-gorsel.<ext>` / `…-image.<ext>`; one `.tiff` with `multipage`) |
| `POST` | `/api/bookmarks/list` | `file` or `document_id` | JSON: `bookmarks` (nested: `title`, `page`, `view`, `top`, `left`, `zoom`, `open`, `bold`, `italic`, `color`, `external`, `children`), `count`, `pages`, `show_on_open`, `signatures` |
| `POST` | `/api/bookmarks/save` | `file`, `tree` (JSON, same shape; `[]` removes), `show_on_open`, `allow_breaking_signatures` | PDF with the new outline (`…-yer-imli.pdf` / `…-bookmarked.pdf`); header `X-Pavrelio-Bookmarks` = JSON `bookmarks`, `signatures` |
| `POST` | `/api/bookmarks/detect` | `file` or `document_id`, `mode` (`headings` \| `pages`), `pages`, `max_levels`, `every` | JSON proposal (`bookmarks`, `count`); nothing is written |
| `POST` | `/api/attachments/list` | `file` or `document_id` | JSON: `attachments[]` (`id`, `name`, `safe_name`, `source` `embedded` \| `annotation`, `page`, `description`, `size`, `mime`, `created`, `modified`, `relationship`, `checksum`, `dangerous`), `pdfa`, `signatures` |
| `POST` | `/api/attachments/save` | `file`, `files` (up to 50, ≤ 100 MB each), `metadata` (JSON list: `description`, `relationship`), `delete` (JSON list of ids), `renames` (JSON `{id: name}`), `allow_breaking_signatures` | PDF (`…-ekli.pdf` / `…-with-attachments.pdf`); header `X-Pavrelio-Attachments` = JSON `added`, `deleted`, `renamed`, `signatures`, `pdfa`, `pdfa_broken` |
| `POST` | `/api/attachments/extract` | `file` or `document_id`, `names` (JSON list of ids) or `all` | The file (`application/octet-stream`, sanitised name) or a ZIP (`…-ekler.zip` / `…-attachments.zip`) |
| `POST` | `/api/images-to-pdf` | `files`, `page_size`, `orientation`, `margin` | PDF from images |
| `POST` | `/api/convert/office` | `files`, `merge` | Word / Excel / PowerPoint / OpenDocument / RTF / CSV to PDF with the installed LibreOffice: a PDF for one file, a ZIP of PDFs for several, one PDF with `merge=true` (max 30 files, 256 MB each) |
| `GET` | `/api/office/status?refresh=` | — | LibreOffice status: `available`, `version`, `path`, `source` (`settings`, `env` or `auto`) |
| `GET` | `/api/settings/office` | — | Same status plus `configured_path` (the path saved in Settings) |
| `POST` | `/api/convert/html` | `files` (`.html`, `.htm`, `.zip`; max 30, 64 MB per page / 256 MB per ZIP), `entry` (page inside a ZIP), `paper` (`a4` default, `letter`, `a3`, `legal`), `orientation` (`portrait`, `landscape`), `margins` (`none`, `narrow`, `normal`), `background` (default true), `scale` (25–200, default 100), `javascript` (default false), `merge` | Local HTML to PDF with the installed Chromium-based browser, network blocked: a PDF for one input, a ZIP of PDFs for several, one PDF with `merge=true`. A ZIP with several pages and no `entry` answers `409` with `{detail, candidates[]}` |
| `GET` | `/api/html/status?refresh=` | — | Browser status: `available`, `version`, `path`, `source` (`settings`, `env` or `auto`) |
| `GET` / `POST` | `/api/settings/browser` | `path` (POST; empty = auto-detect) | Status plus `configured_path`; saved only if the file is a working Chromium-based browser (112+) |
| `GET` | `/api/pdfa/status?refresh=` | — | Ghostscript status: `available`, `version`, `path`, `source`, `too_old` (version of an installed Ghostscript older than 9.55), `min_version` |
| `GET` / `POST` | `/api/settings/ghostscript` | `path` (POST; empty = auto-detect) | Status plus `configured_path`; saved only if the file is a working Ghostscript 9.55+ |
| `POST` | `/api/pdfa` | `file`, `level` (`2b` default, `3b`, `1b`) | PDF/A with the installed Ghostscript (`…-pdfa.pdf`); header `X-Pavrelio-Pdfa` = JSON self-check (`label`, `part`, `conformance`, `output_intent`, `encrypted`, `javascript`, `unembedded_fonts`, `pages`, `gs_version`) |
| `POST` | `/api/settings/office` | `path` | Saves the path of `soffice` after checking that it runs (empty clears it and goes back to auto-detection) |
| `POST` | `/api/ocr` | `file`, `languages`, `mode` | Searchable PDF (`tur+eng`, `skip-text`/`all`) |
| `POST` | `/api/repair` | `file` | Rebuilt PDF; the `X-Pavrelio-Repair` header carries a JSON report (`pages`, `recovered`, `warning_count`, `warnings`) |
| `POST` | `/api/extract` | `file`, `mode`, `layout`, `pages` | `mode` is `text` (TXT), `images` (ZIP) or `tables` (ZIP of CSV); `layout` keeps the page layout (text only); `pages` e.g. `1-3,5` |
| `POST` | `/api/redact/preview` | `file` or `document_id`, `terms` (one per line), `case_insensitive` (default on), `whole_word`, `regex`, `presets` (`email,phone,tckn,iban,card,date`), `pages` | Finds matches on the text layer without changing anything: `matches` (`id`, `page`, `kind`, `text`, masked `preview`, `boxes`), `truncated`, and `warnings` for pages where pdfplumber sees text the search could not locate. Boxes are **displayed points**: origin at the top left of the visible page (CropBox clipped to MediaBox, after `/Rotate`), y down; the same system as `/geometry`. User regular expressions run in a separate process that is killed after 5 s |
| `POST` | `/api/redact` | `file`, `boxes` (JSON `[{page, x0, y0, x1, y1}]` or `[page, x0, y0, x1, y1]` in displayed points; `page` may be `"all"`), optional `terms` (JSON `[{page, text}]`: the kept matches, used to clean bookmarks etc. and to verify), `fill` (`black`/`white`), `label`, `strip_metadata` (default `true`) | Permanently removes the content under the boxes and verifies the result; header `X-Pavrelio-Redact` = JSON `pages`, `text_items`, `glyphs`, `images`, `images_dropped`, `annotations`, `bookmarks`, `fallbacks`, `fallback_kinds`, `verified`, `checks`. 422 and no file if verification fails. Files up to 256 MB |
| `POST` | `/api/protect` | `file`, `user_password`, `owner_password`, `allow_print`, `allow_copy`, `allow_modify` | AES-256 encrypted PDF |
| `POST` | `/api/unlock` | `file`, `password` | Unprotected copy of an encrypted PDF |
| `POST` | `/api/forms/fields` | `file` or `document_id` | AcroForm fields: `xfa` (`none`/`hybrid`/`only`), `signatures`, `pages` and `fields[]` with `name` (fully qualified), `type` (`text`, `multiline`, `checkbox`, `radio`, `combo`, `list`, `signature`), `value`, `required`, `readonly`, `max_length`, `options`, `widgets[]` (`page`, `rect` in displayed points, `export` for checkboxes / radios) |
| `POST` | `/api/forms/fill` | `file`, `values` (JSON `{name: value}`: text, `true`/`false`, export value, list of values), `flatten`, `flatten_all`, `allow_breaking_signatures`, `check_required` | Filled PDF (`…-dolduruldu.pdf` / `…-filled.pdf`); without values and with `flatten=true` it only flattens (`…-duzlestirildi.pdf` / `…-flattened.pdf`); header `X-Pavrelio-Forms` = JSON (`filled`, `flattened`, `missing_required`, `skipped_readonly`, `xfa_removed`, `signatures`) |
| `POST` | `/api/compare` | `old` + `new` (or `old_id` + `new_id` of registered documents), `mode` (`text`/`visual`/`both`), `pages`, `dpi` (50-200), `tolerance` (0-255) | JSON report: `summary` counts, `pairs[]` (matched, added, removed pages) and `changes[]` (`kind`: `inserted`, `deleted`, `changed`, `visual`, `page_added`, `page_removed`, `size`; `old` / `new` parts with `page` and `boxes` in displayed points) |
| `POST` | `/api/annotate` | `file` (or `document_id`), `items` (JSON list: `highlight` `underline` `strikeout` with `quads`, `note`, `freetext`, `ink`, `rect`, `ellipse`, `line`, `arrow`, `stamp`; displayed points), `delete` (ids), `edits` (`{id: {contents}}`), `author`, `flatten`, `flatten_all`, `allow_breaking_signatures` | Annotated PDF (`…-aciklamali.pdf` / `…-annotated.pdf`); header `X-Pavrelio-Annotate` = JSON |
| `GET` / `POST` | `/api/annotations` | `document_id` (or `file`) | JSON: existing annotations (`id`, `page`, `type`, `author`, `contents`, `date`, `rect`) |
| `POST` | `/api/annotate/words` | `document_id` (or `file`), `page` | JSON: words with displayed-point boxes and a line number |
| `POST` | `/api/edit/objects` | `document_id` (or `file`), `page` | JSON: text lines (id, text, box, baseline, size, font, colour, `encoding` full / subset / none, `charset`), images and path groups in displayed points |
| `POST` | `/api/edit/apply` | `file` (or `document_id`), `items` (JSON: `add_text`, `add_image` (`image` = index into `images`), `add_shape`, `delete` (`target` text / image / path, `id`), `replace_text` (`id`, `text`)), `images` (PNG / JPEG uploads), `allow_breaking_signatures` | Edited PDF (`…-duzenlendi.pdf` / `…-edited.pdf`); header `X-Pavrelio-Edit` = JSON with the method per item (`in_place` / `replaced_with_new_font` / `added` / `deleted`) |
| `POST` | `/api/forms/create` | `file` (or `document_id`), `fields` (JSON specs; `replace` + `geometry_only` edits an existing field), `delete` (names), `allow_breaking_signatures` | PDF with the new AcroForm fields (`…-form.pdf`) |
| `POST` | `/api/forms/describe` | `file` (or `document_id`) | Like `/api/forms/fields` plus tooltip, font size, alignment, colours, date format |
| `GET` | `/api/documents/{id}/pages/{n}/image` | `width` (160-2400) | JPEG of the page for the editor |
| `POST` | `/api/compare/report` | same as `/api/compare` | PDF: summary page(s) + the new document with highlight annotations (`…-karsilastirma.pdf` / `…-comparison.pdf`) |
| `POST` | `/api/sign/image` | `mode` (`draw` \| `text` \| `upload`), `file` (the canvas PNG or an uploaded PNG/JPG), `name` + `color` (for `text`) | The signature picture as a transparent, trimmed PNG (a light background becomes transparent, margins are cut, longest side ≤ 1600 px); the typed name uses an oblique Unicode system font |
| `POST` | `/api/sign/visual` | `file`, `image` (PNG), `placements` (JSON `[{page, x, y, w, h}]` in displayed points, origin top left of the visible page, `page` may be `"all"`), `name`, `show_date` | Stamps the picture (image with `/SMask`; `/Rotate` and CropBox handled) as `…-imzali.pdf` / `…-signed.pdf`; header `X-Pavrelio-Sign` = JSON `pages`, `placements`, `replaced_signatures` (digital signatures the rewrite invalidated). Not a cryptographic signature |
| `POST` | `/api/sign/digital` | `file`, `certificate` (`.p12`/`.pfx`), `password`, `reason`, `location`, `contact`, `certify` (`true` for a certification signature), `permission` (`no_changes` \| `form_filling` \| `form_filling_and_annotations`), `timestamp_url` (empty = no network), `placement` (JSON `{page, x, y, w, h}`; makes it visible), `image`, `show_name`, `show_date` | PAdES B-B signature appended as an incremental update (`…-dijital-imzali.pdf` / `…-digitally-signed.pdf`); header `X-Pavrelio-Sign` = JSON `field`, `signer`, `certified`, `permission`, `visible`, `timestamped`, `existing_signatures`. Form fields only (never the URL); wrong password gives one generic 422. Encrypted PDFs are refused; files up to 256 MB |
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
├── native/                                  # Rust/PyO3 accelerators (pavrelio_native, optional)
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
│   ├── browser.py                           # Finding an installed Edge / Chrome / Chromium
│   ├── html_service.py                      # Local HTML / ZIP -> PDF with that browser, network blocked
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
| Accelerators | Rust (PyO3, maturin): word diff for PDF comparison |
| Page rendering | pypdfium2, Pillow |
| Numbers, watermark, images → PDF | ReportLab |
| Digital signatures | pyHanko, pyhanko-certvalidator (MIT); trust roots from certifi (Mozilla, MPL 2.0) |
| Text recognition | Tesseract OCR (Apache 2.0, bundled) |
| PDF/A | Your own Ghostscript installation (AGPL; used if present, never bundled or downloaded) with the ICC sRGB2014 profile (free distribution) |
| HTML → PDF | Your own Edge, Chrome or Chromium installation (used if present, never bundled or downloaded) |
| OCR language packs | `tessdata_fast` models (Apache 2.0), downloaded on request from the official repository and checksum-verified |
| Scan clean-up | NumPy (BSD) and Pillow; no OpenCV |
| Office → PDF | Your own LibreOffice installation (MPL 2.0; used if present, not distributed with Pavrelio) |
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
- Office → PDF needs LibreOffice installed on your computer (it is not included). Layout comes from
  LibreOffice, so complex Word or PowerPoint documents can look slightly different from Microsoft
  Office, and missing fonts are replaced. Excel prints **every sheet** with the page setup stored in the
  spreadsheet (orientation, scaling, print area). Documents are converted one at a time, up to 256 MB
  each; password-protected and macro-enabled files are not supported. LibreOffice installed as a
  Snap or Flatpak may not be able to read Pavrelio's temporary folder.
- **Redaction** removes text *objects*, image pixels, annotations and form values under the chosen areas. It does not see text that was converted to outlines or is part of a scanned image (there is no text layer to search): draw areas for those, or run OCR first and search the recognised text. Glyphs are cut out of the strings using the font's own widths; for fonts whose strings cannot be split (unreadable or unusual encodings, vertical writing) the whole text run is removed at an approximate position and the report says so (`fallbacks`). Content that lives in Type 3 glyph procedures, tiling patterns, shadings or soft-mask groups is not edited, images that cannot be decoded (JBIG2/JPX without a decoder) are dropped instead of painted, and `/Mask` stencils keep their own shape. Embedded font subsets are not shrunk, so which letters a font contains is not hidden. Digital signatures are invalidated, XFA data is removed, and attachments and JavaScript are always removed. Annotations that touch an area are deleted completely. Matching is lenient on purpose (`i`, `ı`, `I`, `İ` are one letter) and a literal term may wrap onto the next line, but words split by hyphenation are not joined. Redaction loads the whole file, so it accepts files up to 256 MB.
- **Signatures.** A *visual* signature is only a picture: anyone can copy or move it, and it says nothing about who placed it or whether the file changed. Adding one rewrites the file, so signatures the file already carries stop being valid (the tool warns and reports how many); sign digitally last. *Digital* signatures use your own PKCS#12 certificate and are written with pyHanko as an incremental update; a certification signature must be the first signature, and a file locked with "no changes" cannot take another one. Only the key types pyHanko supports (RSA, ECDSA, Ed25519) work, and an expired certificate is refused. **Verification is offline:** *no OCSP/CRL requests are made*, so a certificate that was revoked is only reported as revoked when the PDF itself embeds the revocation data (a DSS dictionary, PAdES B-LT); the report says "revocation not checked (offline)" otherwise. **Trust = the Mozilla root bundle plus the certificates you add yourself**: Mozilla's list covers web (TLS) CAs, not the certificate authorities that issue document-signing certificates (for example Turkey's e-signature providers), so such signatures show as "valid but not trusted" until you add their root or intermediate certificate under Settings → Trusted certificates (a certificate you add is a trust anchor: only add ones from a source you are sure about). Intermediate certificates must be embedded in the signature. The claimed signing time is whatever the signer's computer said; only a trusted timestamp token proves it. Qualified-signature (eIDAS) status is not evaluated. Encrypted PDFs are not signed or verified (remove the password first), and signing and verification load the whole file (256 MB limit).
- Other tools reject password-protected PDFs; remove the password with **Remove password** first.
- **Clean up scan** re-renders only pages that consist of a single large image (and have no text or annotations) and only when deskew or enhancement is on; the image is re-created with PDFium at the chosen resolution, so a scan's own invisible OCR layer is dropped (run OCR again afterwards) and a very old, low-resolution scan is not upscaled beyond its "original" setting. Blank detection ignores a 5 % margin band and clusters smaller than a few pixels on a 50 dpi render; pages that carry only a tiny mark (under about 3 mm) count as blank at medium sensitivity, which is why "report only" and the preview exist. Orientation of scanned pages needs Tesseract with its `osd` data (bundled on Windows; pages with a text layer do not need it), is only applied when its confidence is at least 5, and fails quietly on pages with very little text. Deskew searches ±10° on projection profiles, so pages dominated by photos or tables of diagonal lines may be left alone. The encoded images of all re-rendered pages are held in memory until the file is saved (the source is read page by page from disk); every other page is copied untouched.
- Complex columns, vector drawings and nested tables may not be reproduced exactly in editable conversions.
- **PDF/A** needs Ghostscript 9.55+ installed on your computer (it is not included; older versions have known PDF/A and security problems). The built-in check after conversion confirms the PDF/A identification, the sRGB output intent, no encryption and no JavaScript; it is **not** a full PDF/A validation, so use a validator such as veraPDF when compliance matters. Colors are converted to RGB, fonts that cannot be embedded are substituted by Ghostscript (the result reports how many descriptors still lack a font file), transparency is flattened for PDF/A-1b, and interactive elements and attachments may be dropped. Files are converted one at a time.
- **HTML → PDF** needs an installed Chromium-based browser (112+; the Windows built-in Edge qualifies). Only local files are converted and the browser runs with its network blocked, so remote resources (web fonts, CDN CSS / JS, `http(s)` images) are not loaded: put what the page needs into a ZIP. JavaScript is off by default; with *Run JavaScript* a script still cannot reach the network. The page is served to the browser from a throw-away local web server (127.0.0.1, random port and secret path, running only for that conversion) that exposes nothing but the uploaded HTML / ZIP contents, so a page can only use files inside what you uploaded: `file:///…` images, frames, objects or CSS pointing at other files on your disk (or `../` escapes) do not load. References such as `//host/x` and `\\host\share` are neutralised so that a page cannot reach a network share. Layout is the browser's print layout: use `@media print` and `@page` in your CSS for fine control (paper size, orientation and margins chosen in the tool override the page's own `@page`). A browser installed as a Snap or Flatpak package may not be allowed to read Pavrelio's temporary folder; use a regular Chrome / Chromium / Edge install. Running as root (some containers) adds `--no-sandbox`, because Chromium refuses to start otherwise.
- **OCR language packs** need an internet connection once per language (see PRIVACY.md); `tessdata_fast` models are smaller and slightly less accurate than the `best` models. At most four languages can be combined per run.
- **Forms.** Only AcroForms are filled; XFA-only (dynamic) forms are refused, and in hybrid forms the XFA data is dropped. JavaScript calculations and formats of the form are not run (values are written as typed), rich-text fields lose their formatting when edited, and fields that need a font Pavrelio cannot find on the computer fall back to its Latin letters. Saving or flattening re-writes the file, which invalidates existing digital signatures (you must confirm first). Whole file in memory: 256 MB.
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
