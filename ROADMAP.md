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
| 17 | Visual and handwritten signatures | ReportLab / Pillow | High | ⬜ |
| 18 | Certificate-based digital signatures | pyHanko | High | ⬜ |
| 19 | Digital signature verification | pyHanko | High | ⬜ |
| 20 | PDF → PowerPoint | python-pptx / PDFium | Medium | ⬜ |
| 21 | PDF → TXT | pdfplumber | Medium | ✅ |
| 22 | PDF → PDF/A | Compliant PDF/A conversion engine | High | ⬜ |
| 23 | Compare PDFs | PDFium / Pillow / difflib | High | ⬜ |
| 24 | Fill PDF forms | pypdf | High | ⬜ |
| 25 | Flatten PDF forms | pypdf / pikepdf | Medium | ⬜ |
| 26 | Detect and remove blank pages | PDFium / Pillow | Medium | ⬜ |
| 27 | Automatic page orientation | Tesseract OSD | High | ⬜ |
| 28 | Scan deskew | OpenCV | High | ⬜ |
| 29 | Scan image enhancement | OpenCV / Pillow | High | ⬜ |
| 30 | Downloadable OCR language packs | Tesseract | High | ⬜ |

## P3 · Platform

Editing, automation and long-term performance.

| # | Feature | Proposed technology | Impact | Status |
|---:|---|---|---|:---:|
| 31 | HTML → PDF | Chromium / Playwright | Medium | ⬜ |
| 32 | Create PDF forms | ReportLab / pypdf | High | ⬜ |
| 33 | Edit PDF content | Advanced PDF editing engine | Very high | ⬜ |
| 34 | Annotations and markup | pypdf / PDFium | High | ⬜ |
| 35 | Bookmark management | pypdf | Medium | ⬜ |
| 36 | Attachment management | pypdf / pikepdf | Medium | ⬜ |
| 37 | More PDF → image formats | Pillow | Medium | ⬜ |
| 38 | Workflow automation (pipelines) | Python / JSON-based engine | Very high | ⬜ |
| 39 | Ready-made processing presets | JSON | High | ⬜ |
| 40 | More interface languages | Existing i18n infrastructure | High | ⬜ |
| 41 | Optimise performance-critical modules | Rust / PyO3 | High | ⬜ |

## Guiding rules

- Everything stays **offline and local**. Engines that need extra runtimes (LibreOffice, Chromium) are optional and detected at run time; the app never downloads code silently.
- Every bundled dependency must pass the license audit in `scripts/notices.py` (no copyleft in shipped packages unless it is LGPL and dynamically linked).
- New tools get an API endpoint, a UI panel, English and Turkish strings, and tests.
