# Pavrelio roadmap

Pavrelio continues from [We Hate PDF](https://github.com/berksemerci/we-hate-pdf) 1.1.4, which already
ships merge, split, organize, compress, page numbers & watermark, document info, PDF → Word / Excel /
images, images → PDF and OCR. The plan below lists what comes next, by priority.

**Status:** ⬜ planned · 🟨 in progress · ✅ done

| Priority | Meaning |
|---|---|
| **P0** | Must land first; other items depend on it |
| **P1** | Next release line |
| **P2** | After the core is complete |
| **P3** | Longer term |

## P0 · Foundation

The engine work everything else builds on: security, a stronger PDF core, and scale.

| # | Feature | Proposed technology | Impact | Status |
|---:|---|---|---|:---:|
| 1 | PDF encryption (password protection) | pypdf / pikepdf | Very high | ✅ |
| 2 | PDF password removal | pypdf / pikepdf | Very high | ✅ |
| 3 | Advanced PDF processing engine | pikepdf / QPDF | Very high | ✅ |
| 4 | Memory optimisation for large files | Python / streaming / disk spooling | Very high | ✅ |
| 5 | Multi-core parallel processing | ProcessPoolExecutor | High | 🟨 |

### Notes on P0

- **#3 engine:** pikepdf/QPDF now handles merge, split, organize, page count, passwords and
  metadata writing. It recovers damaged files (broken xref tables) and writes object streams, so
  merged text PDFs come out up to ~45% smaller. Page numbers / watermark, the OCR text layer and
  metadata reading still use pypdf.
- **#4 large files:** the per-file limit is now 2 GB (was 100 MB). Uploads and results up to 64 MB
  stay in RAM exactly as before; larger ones are spooled to a private temporary folder (`spool.py`:
  per-run `pavrelio-<pid>-…` folder, random file names, files deleted as soon as they are not
  needed, folder removed on exit, stale folders of crashed runs cleaned up at start). Uploads are
  copied in chunks with the limit enforced on the way, pikepdf/QPDF and PDFium open files by path,
  and merge, split, organize, compress, passwords, document info, previews, PDF → images and
  images → PDF write their output straight to disk (ZIPs are streamed). The store budgets count
  RAM only (256 MB each) plus a disk cap. Measured with a 1 GB PDF: registering a document
  2.1 GB → 0.19 GB peak memory, split 4.5 GB → 0.7 GB, compress 1.9 GB → 0.7 GB, merge of 2 × 500 MB
  4.0 GB → 1.2 GB. QPDF still copies the pages it merges into memory (merge ≈ size of the inputs;
  split peaks at the largest part). Page numbers / watermark, OCR and Word / Excel conversion
  still work on the whole file in memory and accept up to 256 MB. Open: streaming versions of
  those tools and a lazier merge.
- **#5 multi-core:** a shared process pool (`cpu_count - 1`, max 8; `PAVRELIO_WORKERS` overrides)
  runs compression and PDF → images in parallel: about 3× faster on a 200-page scan, about 5× on
  1 GB. Inputs under 8 pages stay serial. Split showed no gain and OCR already runs Tesseract in
  parallel threads. Batch processing (#15) reuses it: its worker thread runs one file at a time and the services parallelise inside each file, so the pool is never nested.
- **Follow-ups:** expose linearised ("fast web view") output, tune Flate compression level.

## P1 · Core tools

The tools people expect from a complete document toolkit.

| # | Feature | Proposed technology | Impact | Status |
|---:|---|---|---|:---:|
| 6 | Word → PDF | LibreOffice headless | Very high | ✅ |
| 7 | Excel → PDF | LibreOffice headless | Very high | ✅ |
| 8 | PowerPoint → PDF | LibreOffice headless | Very high | ✅ |
| 9 | PDF repair | QPDF | High | ✅ |
| 10 | Crop pages | pikepdf / PDFium | High | ✅ |
| 11 | Extract images from PDF | pypdf / pikepdf | High | ✅ |
| 12 | Extract text from PDF | pdfplumber | High | ✅ |
| 13 | Extract tables from PDF | pdfplumber | High | ✅ |
| 14 | Redaction of sensitive data | Secure PDF redaction engine | Very high | ✅ |
| 15 | Batch processing | Background job + worker thread (reuses the pool inside the services) | Very high | ✅ |
| 16 | Advanced compression | QPDF / Pillow | High | ✅ |

### Notes on P1

- **#9, #11, #12, #13, #21:** "Repair PDF" (`/api/repair`, QPDF recovery plus a full rewrite, report in the `X-Pavrelio-Repair` header) and "Extract content" (`/api/extract`: text / images / tables, covering #11–#13 and the PDF → TXT item #21) are in. Images stream from disk into a spooled ZIP; text and tables still load the whole file (256 MB limit).

- **#14:** "Redact sensitive data" (`/api/redact/preview`, `/api/redact`, Protection group) removes content instead of covering it: pikepdf walks the content streams with the text state and CTM (fonts via pdfminer), cuts the glyphs under the boxes out of `Tj`/`TJ` strings and keeps the rest in place with `TJ` adjustments, paints image pixels black in a copy of the image (copy-on-write for shared images and form XObjects), deletes annotations and form values under the boxes, draws an opaque box, cleans metadata, bookmarks, structure texts, attachments, scripts and thumbnails, and always writes a full new file (no incremental history). Search covers terms, validated regular expressions (separate process, 5 s limit) and presets with real validators (TC kimlik checksum, IBAN mod 97, Luhn). The output is re-opened and checked with pdfplumber, pypdf and an own re-trace before it is returned. Known gaps: outlined text and scanned images (use areas or OCR), Type 3 / pattern / soft-mask content, undecodable images are dropped, whole-run fallback for unsplittable fonts, 256 MB limit.

- **#10:** "Crop pages" (`/api/crop`) sets /CropBox from margins in mm or from an auto-detected content box (PDFium at 50 dpi, page by page, worker pool from 8 pages); rotation and an existing CropBox are respected, "Cut permanently" also sets /MediaBox. The page preview with the crop outline is pure front-end math, and `/api/crop/preview` answers for auto-trim. Cropping hides content, it does not delete it.

- **#16:** The Compress tool keeps its three presets and gains an Advanced view: JPEG quality, target DPI (from each image's real size on the page, falling back to the preset's longest-side rule when its placement is unknown), grayscale, lossless-only, identical-stream merging, thumbnail / PieceInfo removal, and optional metadata and embedded-file / JavaScript removal. A breakdown header (`X-Pavrelio-Compress`) feeds a one-line summary.

- **#15:** "Batch" (new sidebar group "Otomasyon" / "Automation") applies one single-file tool to up to 200 files (20 GB in total) as a background job: `POST /api/batch` answers with a `job_id`, `GET /api/batch/{id}` is polled every 700 ms, `/cancel`, `/result` (ZIP + `rapor.txt`) and `DELETE`. `batch_service.OPERATIONS` maps an operation id to its allowed options, parser and service call (the same functions as the single-file endpoints), so a new operation is one registry entry; "rotate all pages" is the only new function. Inputs are spooled to disk on upload and deleted file by file, every output is streamed straight into the job's spooled ZIP, so memory stays flat. One job runs at a time (max 3 queued), a failing file only marks its own row, and jobs are deleted on `DELETE`, at exit and 2 h after they ended. Open: running two light files at once, killing an in-flight LibreOffice conversion on cancel (the current file is finished), saved presets and pipelines (chaining several operations).

- **#6, #7, #8:** One "Office → PDF" tool (`/api/convert/office`, optional merge) runs headless LibreOffice, but **only if the user already has it installed**: it is never bundled or downloaded. It is found via Settings → External programs, `PAVRELIO_SOFFICE`, or the usual install locations; each run uses a private profile and a process-tree kill on timeout. Tested against a fake `soffice`; the real-LibreOffice tests run in CI on Linux.

## P2 · Pro tools

Professional workflows: signatures, archiving, forms and scan clean-up.

| # | Feature | Proposed technology | Impact | Status |
|---:|---|---|---|:---:|
| 17 | Visual and handwritten signatures | ReportLab / Pillow | High | ✅ |
| 18 | Certificate-based digital signatures | pyHanko | High | ✅ |
| 19 | Digital signature verification | pyHanko | High | ✅ |
| 20 | PDF → PowerPoint | python-pptx / PDFium | Medium | ✅ |
| 21 | PDF → TXT | pdfplumber | Medium | ✅ |
| 22 | PDF → PDF/A | Ghostscript (user-installed) | High | ✅ |
| 23 | Compare PDFs | PDFium / Pillow / difflib | High | ✅ |
| 24 | Fill PDF forms | pypdf | High | ✅ |
| 25 | Flatten PDF forms | pypdf / pikepdf | Medium | ✅ |
| 26 | Detect and remove blank pages | PDFium / NumPy / Pillow | Medium | ✅ |
| 27 | Automatic page orientation | Tesseract OSD | High | ✅ |
| 28 | Scan deskew | NumPy / Pillow (no OpenCV) | High | ✅ |
| 29 | Scan image enhancement | NumPy / Pillow (no OpenCV) | High | ✅ |
| 30 | Downloadable OCR language packs | Tesseract | High | ✅ |

### Notes on P2

- **#26, #27, #28, #29:** One tool, "Clean up scan" (`/api/scan/analyze`, `/api/scan/clean`, batch operation `scan`, edit group), with independent steps. Blank pages: PDFium render at 50 dpi, ink = pixels clearly darker than the median paper level outside a 5 % margin band, clusters under 6 px dropped, blank below 0.005 % / 0.02 % / 0.08 % of the page (low / medium / high); text (other than whitespace) or annotations protect a page. Orientation: the text layer's own direction (pdfplumber matrices), else Tesseract OSD (`--psm 0`, new `ocr.detect_orientation`) on a render of about 270 dpi, applied as /Rotate when the confidence is at least 5. Deskew: projection-profile variance on a binarised ~900 px copy, 1° / 0.25° / 0.1° coarse-to-fine inside ±10°, rotation with bicubic resampling and white fill, skipped below 0.2°. Enhance: per-channel background estimate (block shrink, local maximum, blur) and division, auto-levels, 3×3 median despeckle, optional unsharp mask; black & white uses an adaptive (box-mean) threshold and is stored as 1-bit CCITT G4 (Pillow libtiff strip embedded raw, `/BlackIs1 true`), colour and grey as JPEG q80. Only image-only pages are re-rendered; text and vector pages get blank removal and a lossless /Rotate. Per-page work goes through the worker pool from 8 pages. **NumPy licensing:** the NumPy 2.5 wheels (Windows, macOS, manylinux) bundle OpenBLAS (BSD-3-Clause) and the libgfortran runtime (GPL-3.0-or-later WITH GCC-exception-3.1), nothing LGPL. The 2.3 / 2.4 wheels for Linux and macOS also bundle **libquadmath (LGPL-2.1)**, so `pyproject.toml` requires 2.5+ on Python 3.12+ and the release gate now refuses any package whose license text lists libquadmath (and no longer treats `libquadmath` as part of the GCC runtime). Open: preview of the cleaned page, per-page overrides in the preview, keeping an existing OCR layer through re-rendering.

<!-- signatures:begin (#17, #18, #19) -->
- **#17, #18, #19 (signatures):** three tools in the protection group, sharing one signature picture maker and one page placement viewer (`static/sign.js`, `sign-i18n.js`; the viewer reuses the displayed-points geometry of Crop and Redact). *Visual signature* (`signature_image.py`, `sign_visual.py`, `POST /api/sign/image|visual`): drawing on a canvas (smooth quadratic strokes, pen pressure, undo), a typed name in an oblique Unicode system font (`fonts.py` candidates, sheared when no italic face exists; no font is bundled) or an uploaded PNG/JPG whose paper is keyed out (paper level = 60th percentile of the darkest channel, soft ramp, existing transparency kept) and trimmed; stamped through a ReportLab overlay turned into a Form XObject (image with `/SMask`) and placed with a matrix that undoes `/Rotate` and the CropBox origin. Stamping re-saves the file, so earlier digital signatures break (reported as `replaced_signatures`). *Digital signature* (`sign_digital.py`, `POST /api/sign/digital`): pyHanko `PdfSigner` on an `IncrementalPdfFileWriter`, PAdES (`ETSI.CAdES.detached`) with SHA-256, approval or certification (DocMDP 1-3); the output is verified to start with the input bytes and is never re-saved through the engine. PKCS#12 and password live only in the request (generic error for a wrong password or bad file, no logging, fields wiped by the UI right after the request is built). A visible appearance is a ReportLab page imported as the annotation's appearance stream; on rotated pages the stream gets a `/Matrix` so it stays upright. Optional RFC 3161 timestamp (`HTTPTimeStamper`, B-T) only when a URL is entered (http/https, no credentials); that is the tool's only network request. *Verification* (`verify_service.py`, `trust_store.py`, `GET|POST /api/verify`): `validate_pdf_signature` with `allow_fetching=False`, `revocation_mode="soft-fail"` and `trust_roots` = certifi's Mozilla bundle + user anchors (`<data_dir>/trusted-certificates/<sha256>.pem`, Settings → Trusted certificates; keys refused); a DSS in the file is loaded as a validation context, so embedded CRLs/OCSP responses are honoured. Verdicts: trusted, untrusted (self-signed, unknown issuer, expired, ...), invalid (hash mismatch, later changes the diff analysis flags, DocMDP violation, revoked, unreadable). Hidden imports and data for PyInstaller are collected in `pavrelio.spec`; the new dependencies (pyHanko, pyhanko-certvalidator, certifi, asn1crypto, tzlocal, uritools, oscrypto, aiohttp and its helpers) are MIT / BSD / Apache-2.0 / MPL-2.0 and pass the strict license gate. Open: OCSP/CRL fetching on request, qualified-signature (eIDAS) evaluation, PKCS#11 tokens and smart cards, signature fields that are only placeholders, LTV (B-LT/B-LTA) signing, signing with a certificate in the OS store.
<!-- signatures:end -->
<!-- pdfa-ocrlang:begin (#22, #30) -->
- **#22:** "Convert to PDF/A" (`/api/pdfa`, batch operation `pdfa`, convert group) runs the user's own **Ghostscript** (AGPL: never bundled or downloaded; found via Settings → External programs, `PAVRELIO_GHOSTSCRIPT`, `%ProgramFiles%\gs\gs*in\gswin64c.exe` + registry, Homebrew, `gs` on PATH; `--version` must be 9.55 or newer). Run like `office.py` (fixed argv, private work folder, serialized, process-tree kill on timeout) with `-dSAFER -dBATCH -dNOPAUSE -dNOOUTERSAVE -sDEVICE=pdfwrite -dPDFA=<1|2|3> -dPDFACompatibilityPolicy=1 -sColorConversionStrategy=RGB -sProcessColorModel=DeviceRGB` and a generated `PDFA_def.ps` that embeds the bundled **sRGB2014.icc** (ICC's own profile, free to copy, embed and sell unmodified; license text in `licenses/ICC-sRGB2014.txt`, listed in the inventory) as the output intent. A pikepdf self-check (XMP `pdfaid:part`/`conformance`, output intent, no encryption, no JavaScript reachable from the trailer) gates the result and is reported in `X-Pavrelio-Pdfa`; it is not full validation. Inputs of any size go through the spool path (Ghostscript reads the file). Tested against a fake `gs`; the real-Ghostscript tests run in CI on Linux. Open: veraPDF integration, PDF/A-2u/2a, CMYK/gray output intents.
- **#30:** Opt-in OCR language packs (`ocr_languages.py`, `/api/ocr/languages`, Settings → OCR languages). The catalog lists 41 languages with the **size and SHA-256 of each `.traineddata` file from `tesseract-ocr/tessdata_fast` at the pinned commit `87416418657359cb625c412a48b6e1d6d41c29bd`**, computed by downloading every file once. A click starts a background download (HTTPS only, redirects only to GitHub file hosts, size cap, SHA-256 check, atomic rename into `<data folder>/tessdata`, cancel and remove supported). Tesseract reads one tessdata folder only, so OCR builds a **per-run merged folder**: the engine's `configs`, `tessconfigs`, `pdf.ttf` plus hard links (copies across drives) of just the wanted language files; the bundled folder is never modified, which also works for a read-only frozen app and a system Tesseract. Open: automatic update when the pinned commit changes, downloading `best` models, a script-level `osd` install.
<!-- pdfa-ocrlang:end -->
<!-- forms-compare-pptx:begin (#20, #23, #24, #25) -->
- **#24, #25 (fill and flatten forms):** one tool, "Fill form" (`forms_core.py`, `forms_appearance.py`, `forms_service.py`, `static/forms.js`, `POST /api/forms/fields|fill`, batch operation `flatten`). The field tree is read with pikepdf (inherited /FT /Ff /DA /Q /MaxLen /Opt, fully qualified names); widgets are mapped to pages through the pages' /Annots and their /Rect is converted to displayed points (`redact_engine.user_rect_to_display`, so /Rotate and CropBox are honoured and the UI reuses `placeBox`). The UI shows a side list grouped by page plus real inputs positioned over the page preview, both bound to one value. Filling sets /V (checkbox / radio /AS and the widget's own on-state name, not a hard-coded /Yes; missing button appearances are drawn), drops /RV, and writes **real appearance streams** for text and choice fields: one multi-page ReportLab PDF (a page per widget, so one shared font subset) imported as Form XObjects, with the field's /DA colour, /Q alignment, auto size, comb, multiline wrapping, list-box rows, /MK colours and borders and /MK /R rotation as /Matrix. Base-14 fonts are kept when the text fits WinAnsi; otherwise the system Unicode font of `fonts.py` is embedded (Turkish ğ ş ı İ). /NeedAppearances is removed afterwards. Read-only and signature fields are skipped and reported; maximum length, options and unknown names are errors; required fields are reported (`missing_required`) and can block the save (`check_required`; the UI blocks it). **Flatten** uses QPDF's `flatten_annotations` (it applies /Rotate and each appearance's /Matrix and /BBox), after the appearances exist; the non-widget annotations are set aside first unless "flatten all annotations", leftover widgets and the AcroForm are removed. XFA: AcroForm-less XFA is detected and refused, hybrid forms lose their /XFA entry (reported). Documents with digital signatures are refused unless `allow_breaking_signatures`, for fill and flatten alike. Open: JavaScript formats / calculations, rich text, filling signature fields, partial flatten (one field), creating forms (#32).
- **#23 (compare PDFs):** `compare_service.py`, `compare_tasks.py`, `static/compare.js`, `POST /api/compare` and `/api/compare/report`. Words per page come from pdfplumber (content-stream order, displayed points); both documents are compared as one word sequence with `difflib.SequenceMatcher` (NFKC-normalised words mapped to integers, autojunk above 60 000 words), so re-wrapping and re-pagination are not changes, and every opcode is mapped back to pages and merged line boxes. Pages are paired from the shared words (majority of equal words per new page, kept monotone); the leftovers between two anchors are paired by position, pages whose words (≥ 80 %) all exist elsewhere count as re-flowed, and the rest are `page_added` / `page_removed` (their words are not listed one by one). Visual mode renders matched pairs with PDFium at 100 dpi in the worker pool (words and pixels from 8 pages), takes the per-channel difference over a common white canvas, applies a tolerance, reduces the mask to an 8 px grid, dilates it and labels 8-connected components in pure NumPy / Python (no OpenCV or SciPy), then trims each box back to the real pixels; in `both` mode the full text lines of text changes are masked out so yellow only marks differences that are not text. The report PDF is the new document with `/Highlight` annotations (with appearance streams: green for inserted / changed, yellow for visual; boxes converted to user space for rotated pages) after ReportLab summary pages that also list deletions and removed pages. Open: matching text-less pages by picture content, move detection, moved-text and table-aware diffs, comparing annotations or form values.
- **#20 (PDF → PowerPoint):** `pptx_service.py`, `pptx_tasks.py`, `POST /api/convert/powerpoint`, batch operation `powerpoint`; `python-pptx` (MIT) moved from the dev to the runtime dependencies (its XlsxWriter, lxml and typing_extensions are BSD / PSF; the strict licence gate passes). *Keep layout*: PDFium render per page at the chosen dpi as a full-slide picture. *Editable*: PDFium drops the page's top-level text objects (then images, then simple paths) from its in-memory page, so images are cut out of a text-free render, the rest is rendered as a background picture (omitted when blank) and the text is rebuilt from pdfplumber words: grouped into lines (split at gaps wider than two font sizes) and paragraph blocks, one text box per block with line breaks, no wrapping, font family / size / bold / italic from the font name, colour from the fill colour, the box top lifted by 0.12 em to match PowerPoint's line box. Rectangles and straight lines become shapes only when all vector graphics of the page are simple (no curves, shadings or forms, at most 400 shapes). Scans, sideways text and text inside forms make the page a single picture. Slide size = first page (clamped to 1-56 in), other pages are scaled and centred; notes carry the page text. Open: fonts that PowerPoint lacks are only mapped by name, curves as freeform shapes, tables as PowerPoint tables, hidden OCR text as invisible text boxes.
<!-- forms-compare-pptx:end -->

## P3 · Platform

Editing, automation and long-term performance.

| # | Feature | Proposed technology | Impact | Status |
|---:|---|---|---|:---:|
| 31 | HTML → PDF | Installed Edge / Chrome / Chromium (headless, offline) | Medium | ✅ |
| 32 | Create PDF forms | ReportLab / pypdf | High | ✅ |
| 33 | Edit PDF content | Advanced PDF editing engine | Very high | ✅ |
| 34 | Annotations and markup | pypdf / PDFium | High | ✅ |
| 35 | Bookmark management | pypdf | Medium | ✅ |
| 36 | Attachment management | pypdf / pikepdf | Medium | ✅ |
| 37 | More PDF → image formats | Pillow | Medium | ✅ |
| 38 | Workflow automation (pipelines) | Python / JSON-based engine | Very high | ✅ |
| 39 | Ready-made processing presets | JSON | High | ⬜ |
| 40 | More interface languages | Existing i18n infrastructure | High | ⬜ |
| 41 | Optimise performance-critical modules | Rust / PyO3 | High | ⬜ |

### Notes on P3

<!-- editor-tools:start -->
- **Page editor surface (shared by #32, #34 and the future #33):** `static/editor.js` (`PavEditor`, the plugin API is documented at the top of the file), `static/editor-i18n.js`, `editor_core.py`, `GET /api/documents/{id}/pages/{n}/image?width=` (PDFium JPEG up to 2400 px for zooming). A tool-agnostic component: page viewer with zoom and page navigation, one SVG overlay in displayed points (so /Rotate and CropBox are handled once, by `editor_core`), select / move / resize with handles, snapshot-based undo / redo, keyboard delete / nudge, and a side list. Item types register `render / bounds / hitTest / move / resize / label / serialize / onDelete`; tools register a drawing mode (`rect`, `line`, `path`, `click`, `custom`).
- **#34 (annotations and markup):** `annotate_service.py`, `static/annotate.js`, `POST /api/annotate`, `GET|POST /api/annotations`, `POST /api/annotate/words`. Highlight / underline / strikeout (word boxes from the redaction engine's glyph walker, grouped per line; /QuadPoints top-left, top-right, bottom-left, bottom-right; highlight uses the Multiply blend mode), sticky note (/Text with /Popup, author from a localStorage setting), free text (/DA with /Helv from /AcroForm /DR, appearance by ReportLab with the Unicode font when needed), ink, rectangle, ellipse, line and arrow (/LE), and stamps. Every annotation has a real /AP; appearances are drawn upright in the displayed frame and given a /Matrix for /Rotate. Existing annotations are listed (id `page:index`), can be deleted (their popup and replies go too) and their contents edited (a FreeText is redrawn). "Flatten" burns the new annotations (or all with `flatten_all`) in with QPDF, setting links and widgets aside and protecting /AcroForm. Digital signatures are refused unless `allow_breaking_signatures`. Open: squiggly, polygons, replies, moving existing annotations, a batch "remove annotations".
- **#32 (create forms):** `forms_create.py`, `static/formcreate.js`, `POST /api/forms/create`, `POST /api/forms/describe`. Text, multi-line, date (a text field; the format is a /TU hint plus a private /PavFormat key, no JavaScript), checkbox, radio group, drop-down, list and empty signature fields with name validation (unique, no dots), tooltip, required, read-only, default value, colours; /MK /R keeps widgets upright on rotated pages; text and choice appearances reuse `forms_service.write_appearances`, buttons get on/off streams; /NeedAppearances false. Existing fields can be moved (in place), edited (rewritten) or deleted. /DR /Helv carries the Turkish letters through /Differences; full Unicode lives in the generated appearances. Open: push buttons, comb fields, password fields (kept but not editable), calculation / format scripts.
<!-- editor-tools:end -->
<!-- bookmarks-attachments-images:start -->
- **#35 (bookmarks):** `bookmarks_service.py`, `bookmarks_detect.py`, `edit_guard.py`, `static/bookmarks.js`, `POST /api/bookmarks/{list,save,detect}`, batch `bookmarks-auto` / `bookmarks-remove`. The outline is read by walking `/First` / `/Next` (loop and size safe), resolving named destinations (`/Dests`, `/Names`) and `/GoTo` actions; URI actions are kept, other actions are preserved by reference. Saving rebuilds the whole outline with `/Parent /Prev /Next /First /Last /Count` (negative for closed items) and Unicode titles; the rest of the file is untouched except `/PageMode`. Heading detection uses pdfplumber lines: body size = the most common size, headings = clearly larger lines (or short bold lines), running headers and page numbers dropped, styles ranked into levels. Signed files need `allow_breaking_signatures`. Open: `/FitR` round trip, structure-element links, headings of scanned pages.
- **#36 (attachments):** `attachments_service.py`, `static/attachments.js`, `POST /api/attachments/{list,save,extract}`, batch `attachments-remove`. Embedded files and `/FileAttachment` annotations are listed; added files get a size, dates, MD5 and optional `/AFRelationship` + `/AF`. `safe_filename` removes paths, reserved Windows names and over-long names; risky extensions are flagged `dangerous`. Attachments are never opened. Open: attachments inside portfolios (`/Collection`), per-file replace.
- **#37 (image formats):** `image_formats.py`, `static/imageformats.js`; WebP, TIFF, BMP, GIF and colour modes for PDF → images and the batch `images` operation. A multi-page TIFF is appended page by page with Pillow's `AppendingTiffWriter` (`save_all` would gather the pages in a list); pages are rendered by the worker pool into scratch PNGs first. Images → PDF now turns each frame of a multi-page TIFF into a page.
<!-- bookmarks-attachments-images:end -->
<!-- html-pdf:start -->
- **#31 (HTML → PDF):** `browser.py` (detection: settings `browser_path` → `PAVRELIO_BROWSER` → Edge / Chrome registry and install folders on Windows, `/Applications` on macOS, `chromium` / `google-chrome` / `microsoft-edge` on `PATH` plus snap / flatpak exports on Linux; `--version` must name a Chromium of 112 or newer, and a Windows exe that prints nothing falls back to the version folder or `*.VisualElementsManifest.xml` next to it), `html_service.py`, `static/htmlpdf.js`, `POST /api/convert/html`, `GET /api/html/status`, `GET|POST /api/settings/browser`, batch `html`. **Local files only, network blocked on three layers:** `--proxy-server=127.0.0.1:9` with `--proxy-bypass-list=<-loopback>` plus `--host-resolver-rules="MAP * ~NOTFOUND"`; a Content-Security-Policy meta (`default-src 'none'`, only `'self' data: blob:`) injected into the temporary copy; the page is served by a throw-away `PageServer` (127.0.0.1, random port and secret path prefix, GET/HEAD only, nothing outside the extracted folder, no symlinks, closed after each run) instead of `file://`, so Chromium refuses every `file:` resource and a page cannot embed files from the rest of the disk (tested with img / iframe / object / embed / CSS `url()` / `@import` / `../` / scripts, JS on and off); the proxy bypass is `<-loopback>;127.0.0.1:<port>` and the resolver rules `EXCLUDE 127.0.0.1`; and `//host/x` / `\\host\x` / `file://host/x` references (which a `file:` page would turn into SMB paths on Windows) rewritten to `blocked://`. The real-Edge test starts a local HTTP server and asserts it never receives a request (also with JavaScript on).
- **#31 decisions:** JavaScript is switched off with the CSP (`script-src 'none'`), not with `--blink-settings=scriptEnabled=false`, because Edge never finishes printing with that switch; "Run JavaScript" relaxes the CSP and adds `--virtual-time-budget=5000`. Paper, orientation, margins, scale and background are an injected print stylesheet (`@page`, `zoom`, `print-color-adjust`; with backgrounds off they are stripped, since headless Chromium prints them by default). ZIPs are unpacked safely (no `..`, absolute or drive paths, no symlinks, at most 2000 files / 512 MB); the entry is the chosen `entry`, the only page, or the shallowest `index.html`, otherwise the API answers 409 with the candidates. A browser that runs as root gets `--no-sandbox` (Chromium refuses otherwise). Open: snap / flatpak browsers may be unable to read the spool folder.
<!-- html-pdf:end -->

<!-- content-edit:start -->
- **#33 (edit PDF content, v1):** `edit_objects.py`, `edit_service.py`, `edit_text.py`, `static/contentedit.js` (+ `-i18n`, `.css`), `POST /api/edit/objects`, `POST /api/edit/apply`; `redact_engine.Walker` gained `only` (remove exactly these glyph sequence numbers) and `replacements`, and glyphs now carry font, code, colour and text state. Text lines are glyph runs grouped by font, size, baseline and gap (`t<first>-<last>` = glyph sequence numbers, valid because the same walk numbers glyphs again when the page is rewritten); images are `i<n>` placements, vector paths `p<first>-<last>` groups of touching painted paths. **Replacing a line**: a font can encode new text when it is not embedded and one-byte (Standard-14, /Differences: the whole encoding, `encoding: full`) or, for embedded / composite fonts, only for characters already used with that font on the page (`subset`; those codes surely have glyphs; no font program is parsed). If every character is available the old glyphs are cut out and the new codes written at the same place with the same font, size and colour, keeping the old advances so nothing after the line moves (`in_place`, overflow reported); otherwise the glyphs are removed and the text is drawn at the same baseline with a system face of the closest family / weight / style (`replaced_with_new_font`). Deleting text, images (copy-on-write for shared XObjects and forms) and paths removes the operators; nothing is covered. Added text / images (SMask for transparency, JPEG passed through) / shapes are appended after the original content wrapped in `q` ... `Q`. Output is verified (page count, deleted text gone and added text present by pdfplumber and pypdf) or no file is produced. Open: moving or resizing existing objects, reflowing paragraphs, editing text in Type 3 fonts, text inside patterns / shadings, glyph-level coverage of non-subset embedded fonts (needs a font parser), image replacement.
<!-- content-edit:end -->

<!-- workflows:start -->
- **#38 (workflows):** `batch_service.prepare_pipeline`, `static/workflow.js` (+ `-i18n`, `.css`), `POST /api/batch` with `operation=pipeline` and `options={"steps": [...]}`. A workflow is wrapped in one combined `Operation` (kind and upload limit of the first step), so the batch machinery (queue, ZIP, report, cancel, cleanup) is unchanged. Each step is parsed and engine-checked like a single operation; `Operation.pdf_output` marks steps that end a chain (`images`, `extract`, `powerpoint`), Office / HTML must be first, at most 12 steps. Per file the steps run in order; every intermediate result is a spool Blob owned by the chain and deleted as soon as the next step has read it (also on failure), and a later step checks its own size limit (e.g. 256 MB for memory-bound tools). Errors name the step (`2. adım: …` / `Step 2: …`, translated recursively by `i18n.translate`). Output names get `-islenmis` / `-processed` unless the last step makes a non-PDF. The UI snapshots the picked operation and its options as a step (reusing `batchOptions()`), reorders / removes steps, keeps named workflows in `localStorage` and exports / imports `{"format": "pavrelio-workflow", "version": 1, "name", "steps"}` JSON; passwords (protect / unlock) are never stored or exported and are typed on the step, and are cleared after a start like every other password. Open: cancelling between the steps of one file, per-step progress, conditional steps, watched folders, merge / split steps (many-to-one and one-to-many).
<!-- workflows:end -->

## Guiding rules

- Everything stays **offline and local**. Engines that need extra runtimes (LibreOffice, Chromium) are optional and detected at run time; the app never downloads code silently.
- Every bundled dependency must pass the license audit in `scripts/notices.py` (no copyleft in shipped packages unless it is LGPL and dynamically linked).
- New tools get an API endpoint, a UI panel, English and Turkish strings, and tests.
