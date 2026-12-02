# Privacy Policy

_Last updated: 2 December 2026 · applies to Pavrelio 1.1.3 and later_

Pavrelio is a desktop application that works entirely on your own computer. This policy
explains what the app does — and does not do — with your data.

## Your documents

- All processing (merging, splitting, compressing, OCR, conversions…) happens locally on your
  device. **Your files are never uploaded to any server.**
- The app runs a small web server that listens only on `127.0.0.1` (your own computer). Other
  devices on your network cannot reach it.
- Documents are kept in memory while you work with them and are discarded when the app closes.
  Large files are the exception: see [Temporary files](#temporary-files) below. Apart from that,
  the only files the app writes are the results you choose to save.

## Temporary files

To work with very large PDFs (up to 2 GB per file) without exhausting your memory, Pavrelio
writes some data to disk temporarily:

- **When:** a PDF you open or a result the app produces that is larger than 64 MB is kept in a
  temporary file instead of in memory. Smaller files never touch the disk this way. Some tools
  also write short-lived scratch files while they work: page images during text recognition
  (OCR), rendered pages for PDF → images, and a copy of the document that the parallel worker
  processes read.
- **Where:** in a private folder named `pavrelio-<number>-<random>` inside your system's
  temporary folder (on Windows that is under your user profile, `%TEMP%`). The folder is created
  the first time you open a file, is readable only by your user account on
  macOS and Linux (permissions `0700`; on Windows it inherits your profile's access rules), and
  every file in it has a random name.
- **When it is deleted:** each file is deleted as soon as it is no longer needed — when the
  request finishes, when the result has been downloaded or saved, when a preview document is
  closed or replaced by newer ones. The whole folder is removed when the app closes. If the app
  crashes or is killed, the next start removes the leftover folder; it only ever removes
  folders that Pavrelio itself created (recognised by their name and a marker file) and whose
  process is gone or that have been idle for more than a day.
- Temporary files are never uploaded or shared; like everything else, they stay on your computer.
  They are ordinary files, not encrypted: anyone with access to your user account can read them
  while the app is working, and deleted files may remain recoverable from the disk until
  overwritten, as with any file you delete. Turn on disk encryption (BitLocker, FileVault,
  LUKS) if that matters to you.

## Office → PDF and LibreOffice

The *Office → PDF* tool does not convert documents itself: it starts the **LibreOffice you have
already installed**, on your own computer, in its headless mode. Pavrelio does not include,
download or install LibreOffice.

- Your documents are handed to LibreOffice through temporary files in the private folder
  described above; nothing is uploaded anywhere, and in this mode LibreOffice does not run
  document macros.
- It runs with a **private, temporary profile** that Pavrelio creates for each conversion in that
  folder and deletes afterwards, so your own LibreOffice settings and recent-document lists are
  neither read nor changed.
- If you choose a LibreOffice location under *Settings → External programs*, that path is saved
  in `settings.json` in the data folder below. It is only ever used to start that program.

## What the app does not do

- No account or sign-up.
- No analytics, tracking, advertising or telemetry.
- No crash reports or usage statistics are sent anywhere.

## Network access

The app makes **one** kind of network request, and you can turn it off:

| Request | When | What is sent | Purpose |
|---|---|---|---|
| Update check to `api.github.com` | On start-up (at most every 6 hours) while *Check for updates automatically* is enabled under Settings → Updates, and whenever you press *Check now* there | A standard HTTPS request with the app version in the `User-Agent` header. No documents, file names or personal data. | Show a notice when a newer version is released |

As with any website, GitHub receives your IP address when this request is made. GitHub's handling
of that data is described in the
[GitHub Privacy Statement](https://docs.github.com/site-policy/privacy-policies/github-general-privacy-statement).

Links you click yourself — for example *Buy me a coffee*, *Source code* or the update download
link — open in your web browser and are subject to the privacy policies of those websites.

## Data stored on your computer

The app stores a few preferences locally (theme, language, the *Check for updates* setting,
the optional LibreOffice path in `settings.json`, and webview storage) in your user profile:

- Windows: `%LOCALAPPDATA%\Pavrelio`
- macOS: `~/Library/Application Support/Pavrelio`
- Linux: `~/.local/share/pavrelio`

A diagnostic log file (`pavrelio.log`) may also be written there. It never leaves your
computer. Delete the folder to remove all of this data.

## Children

The app collects no personal data from anyone, including children.

## Changes

Changes to this policy are published in this file in the
[project repository](https://github.com/berksemerci/pavrelio) together with a new app release.

## Contact

Questions or concerns: open an issue at
<https://github.com/berksemerci/pavrelio/issues>.

---

## Gizlilik Politikası (Türkçe özet)

- Tüm işlemler bilgisayarınızda yapılır; **belgeleriniz hiçbir sunucuya yüklenmez.**
- Belgeler çalışırken bellekte tutulur. 64 MB'ı aşan büyük dosyalar (dosya başına en fazla 2 GB),
  belleği doldurmamak için sistemin geçici klasöründe yalnızca sizin hesabınızın okuyabildiği,
  rastgele adlı özel bir klasöre (`pavrelio-…`) yazılır. Her geçici dosya işi bittiği anda, tüm
  klasör ise uygulama kapanırken silinir; uygulama çökerse sonraki açılışta temizlenir. OCR ve
  görsel dönüşümü sırasında oluşan geçici sayfa görüntüleri de aynı şekilde silinir. Bunun dışında
  yalnızca sizin kaydettiğiniz sonuçlar diske yazılır.
- Hesap, analiz, reklam, takip veya telemetri yoktur.
- Tek ağ isteği, kenar çubuğundan kapatılabilen güncelleme denetimidir: `api.github.com`'dan
  yalnızca son sürüm numarası okunur; belge, dosya adı veya kişisel veri gönderilmez. Bu sırada
  GitHub, her web isteğinde olduğu gibi IP adresinizi görür.
- Office → PDF aracı, bilgisayarınızda **zaten kurulu olan LibreOffice**'i yerel olarak çalıştırır
  (Pavrelio LibreOffice'i içermez, indirmez); belgeler hiçbir yere yüklenmez ve LibreOffice her
  dönüştürmede, sonra silinen özel bir geçici profille açılır. Ayarlar'da seçtiğiniz LibreOffice yolu
  yalnızca bilgisayarınızdaki `settings.json` dosyasında saklanır.
- Tema, dil ve güncelleme tercihi yalnızca bilgisayarınızda saklanır (yukarıdaki klasörler).
- Sorular için: <https://github.com/berksemerci/pavrelio/issues>
