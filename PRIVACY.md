# Privacy Policy

_Last updated: 2 December 2026 · applies to Papirus 1.1.3 and later_

Papirus is a desktop application that works entirely on your own computer. This policy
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

To work with very large PDFs (up to 2 GB per file) without exhausting your memory, Papirus
writes some data to disk temporarily:

- **When:** a PDF you open or a result the app produces that is larger than 64 MB is kept in a
  temporary file instead of in memory. Smaller files never touch the disk this way. Some tools
  also write short-lived scratch files while they work: page images during text recognition
  (OCR), rendered pages for PDF → images, and a copy of the document that the parallel worker
  processes read.
- **Where:** in a private folder named `papirus-<number>-<random>` inside your system's
  temporary folder (on Windows that is under your user profile, `%TEMP%`). The folder is created
  the first time you open a file, is readable only by your user account on
  macOS and Linux (permissions `0700`; on Windows it inherits your profile's access rules), and
  every file in it has a random name.
- **When it is deleted:** each file is deleted as soon as it is no longer needed — when the
  request finishes, when the result has been downloaded or saved, when a preview document is
  closed or replaced by newer ones. The whole folder is removed when the app closes. If the app
  crashes or is killed, the next start removes the leftover folder; it only ever removes
  folders that Papirus itself created (recognised by their name and a marker file) and whose
  process is gone or that have been idle for more than a day.
- Temporary files are never uploaded or shared; like everything else, they stay on your computer.
  They are ordinary files, not encrypted: anyone with access to your user account can read them
  while the app is working, and deleted files may remain recoverable from the disk until
  overwritten, as with any file you delete. Turn on disk encryption (BitLocker, FileVault,
  LUKS) if that matters to you.

## Office → PDF and LibreOffice

The *Office → PDF* tool does not convert documents itself: it starts the **LibreOffice you have
installed on your own computer**, in its headless mode. Papirus does not include LibreOffice; if
it is missing, the app can install it, with your consent, with your system's package manager (see
[Automatic installation of external programs](#automatic-installation-of-external-programs)).

- Your documents are handed to LibreOffice through temporary files in the private folder
  described above; nothing is uploaded anywhere, and in this mode LibreOffice does not run
  document macros.
- It runs with a **private, temporary profile** that Papirus creates for each conversion in that
  folder and deletes afterwards, so your own LibreOffice settings and recent-document lists are
  neither read nor changed.

## HTML → PDF and your browser

The *HTML → PDF* tool does not render pages itself: it starts the **Edge, Chrome or Chromium you
have installed**, headless, on your own computer. Papirus does not include a browser; if none is
found, the app can install one, with your consent, with your system's package manager (see
[Automatic installation of external programs](#automatic-installation-of-external-programs)).

- Your pages (or the unpacked ZIP) are handed to the browser through temporary files in the
  private folder described above; **nothing is uploaded anywhere**, and the files are deleted
  when the conversion ends.
- The browser runs with a **throw-away profile** inside that folder (and its config and cache
  folders pointed there as well), so your own browser's profile, history, cookies, extensions
  and settings are neither read nor changed. Sync, background networking, component updates,
  crash reporting and extensions are switched off.
- **The network is blocked:** the browser is told to use a dead local proxy and to resolve no
  host names, a Content-Security-Policy that allows only local `file:` / `data:` / `blob:`
  sources is added to the temporary copy of the page, and references that would point to a
  network share (`//host/x`, `\\host\share`, `file://host/x`) are neutralised. Remote images,
  fonts, stylesheets and scripts therefore simply do not load, and nothing is requested from the
  internet or your local network. JavaScript is off unless you turn it on for a page.
- The page is never opened from your disk (`file:`). Papirus serves the temporary copy to the
  browser from a **throw-away web server on 127.0.0.1** (random port, random secret path, GET only,
  nothing outside that folder, closed as soon as the conversion ends), so a page can only use the
  files inside the HTML or ZIP you gave it and cannot pull other files from your computer into
  the PDF.

## PDF/A and Ghostscript

The *Convert to PDF/A* tool does not convert documents itself: it starts the **Ghostscript you
installed on your own computer**. Papirus does not include Ghostscript (it is licensed under the
AGPL); if it is missing, the app can install it, with your consent, with your system's package manager (see
[Automatic installation of external programs](#automatic-installation-of-external-programs)).

- Your documents are handed to Ghostscript through temporary files in the private folder
  described above; **nothing is uploaded anywhere**. Ghostscript is started with its `-dSAFER`
  sandbox, one run at a time, and the files are deleted when the conversion ends.

## OCR language packs (optional download)

English and Turkish text recognition is built in. **Only when you click *Download* next to a
language** under *Settings → OCR languages*, Papirus makes one HTTPS request for that language's
data file:

- **From:** `raw.githubusercontent.com`, the official `tesseract-ocr/tessdata_fast` repository
  (at a fixed, pinned commit); redirects are followed only within GitHub's own file hosts.
- **What is sent:** an ordinary `GET` request for `<language>.traineddata` with
  `User-Agent: Papirus/<version>`. **Nothing about your documents, file names or settings is
  sent.** As with any website, GitHub receives your IP address.
- **Checks:** the size and a SHA-256 checksum of every file are built into Papirus; a file that
  does not match is deleted and not used.
- **Stored in:** a `tessdata` folder inside the data folder below. *Remove* deletes the file again.

No language is ever downloaded automatically.

## Digital signatures

- The *Add signature* tool stamps a picture on a page and the *Verify signatures* tool reads the
  PDF; both work entirely on your computer.
- The *Digital signature* tool needs your **PKCS#12 certificate file and its password**. They are
  sent only to the app's local server on your own computer (in the request body, never in a URL),
  used in memory to create the signature, and then discarded: they are not written to disk, not
  logged and not kept, and the password field is cleared as soon as the request has been sent.
- Certificates you add under *Settings → Trusted certificates* are public certificates; they are
  copied into a `trusted-certificates` folder inside the data folder below (files that contain a
  private key are refused).
- Verification is offline: it does not contact certificate authorities, OCSP or CRL servers.
- **Optional timestamp.** If, and only if, you tick *Add an RFC 3161 timestamp* and enter a server
  address, the *Digital signature* tool sends **one HTTPS/HTTP request to that address**: a
  timestamp request containing a hash (digest) of the signature value, not your document. The
  server you chose sees that request and your IP address, and its own privacy policy applies.
  The option is off by default; while it is off the tool makes no network request at all.

## What the app does not do

- No account or sign-up.
- No analytics, tracking, advertising or telemetry.
- No crash reports or usage statistics are sent anywhere.

## Automatic installation of external programs

LibreOffice (Office → PDF), Ghostscript (PDF/A), a Chromium-based browser (HTML → PDF) and
Tesseract (OCR) are separate programs. When one is missing, the desktop app **asks once** whether
it may install missing programs. Only if you agree does Papirus install them with the operating
system's package manager — `winget` on Windows, Homebrew on macOS, `apt-get`/`dnf` through
`pkexec` on Linux — showing a notification while it runs. Windows or your desktop may ask for
administrator permission. Your choice is the switch *Install missing programs automatically* under
*Settings → External programs*, which also shows each program's status, a retry button and, when a
program cannot be installed automatically, a link to its own download page. Nothing is ever
installed when Papirus runs in a browser instead of its desktop window.

### Diagnostic log

Papirus keeps a small log on this computer (`logs/papirus.log` in its data folder, at most about
1 MB): start-up, installations of external programs and updates. It contains no document names or
contents and is never sent anywhere. *About → Copy diagnostic info* copies the version, system,
program status and the end of this log to your clipboard, so you can paste it into a bug report
if you choose to.

## Network access

The app makes the requests below. None of them sends documents, file names or personal data. The
optional signature timestamp is described under [Digital signatures](#digital-signatures).

| Request | When | What is sent | Purpose |
|---|---|---|---|
| Update check to `api.github.com` | On start-up (at most every 6 hours) while *Check for updates automatically* is enabled under About → Updates, and whenever you press *Check now* there | A standard HTTPS request with the app version in the `User-Agent` header. No documents, file names or personal data. | Show a notice when a newer version is released |
| Update download from `github.com` | Only after you press *Install update* in About and confirm | HTTPS `GET`s for this platform's release package and its `SHA256SUMS.txt`. No documents, file names or personal data. | Install the new version (the package is verified against the checksum before it is started) |
| Package manager (winget, Homebrew, apt/dnf) | Only after you agreed: on start-up when LibreOffice, Ghostscript, a Chromium-based browser or Tesseract is missing (at most once a day per program), or when you press *Install now* | The package manager downloads the program from its own catalogue under its own privacy terms. Papirus sends nothing itself. | Install the external programs some tools need |
| OCR language file from `raw.githubusercontent.com` | Only when you click *Download* for a language under Settings → OCR languages | An ordinary HTTPS `GET` for one `.traineddata` file with the app version in the `User-Agent` header. No documents, file names or personal data. | Install an extra OCR language (verified against a built-in SHA-256 checksum) |

As with any website, GitHub receives your IP address when this request is made. GitHub's handling
of that data is described in the
[GitHub Privacy Statement](https://docs.github.com/site-policy/privacy-policies/github-general-privacy-statement).

Links you click yourself — for example *Buy me a coffee*, *Source code* or the update download
link — open in your web browser and are subject to the privacy policies of those websites.

## Data stored on your computer

The app stores a few preferences locally (theme, language, the *Check for updates* setting,
OCR language files you chose to download in `tessdata`, and webview storage) in your user profile:

- Windows: `%LOCALAPPDATA%\Papirus`
- macOS: `~/Library/Application Support/Papirus`
- Linux: `~/.local/share/papirus`

A diagnostic log file (`papirus.log`) may also be written there. It never leaves your
computer. Delete the folder to remove all of this data.

## Children

The app collects no personal data from anyone, including children.

## Changes

Changes to this policy are published in this file in the
[project repository](https://github.com/NidusByte-Tech/papirus) together with a new app release.

## Contact

Questions or concerns: open an issue at
<https://github.com/NidusByte-Tech/papirus/issues>.

---

## Gizlilik Politikası (Türkçe özet)

- Tüm işlemler bilgisayarınızda yapılır; **belgeleriniz hiçbir sunucuya yüklenmez.**
- Belgeler çalışırken bellekte tutulur. 64 MB'ı aşan büyük dosyalar (dosya başına en fazla 2 GB),
  belleği doldurmamak için sistemin geçici klasöründe yalnızca sizin hesabınızın okuyabildiği,
  rastgele adlı özel bir klasöre (`papirus-…`) yazılır. Her geçici dosya işi bittiği anda, tüm
  klasör ise uygulama kapanırken silinir; uygulama çökerse sonraki açılışta temizlenir. OCR ve
  görsel dönüşümü sırasında oluşan geçici sayfa görüntüleri de aynı şekilde silinir. Bunun dışında
  yalnızca sizin kaydettiğiniz sonuçlar diske yazılır.
- Hesap, analiz, reklam, takip veya telemetri yoktur.
- Güncelleme denetimi (Hakkında bölümünden kapatılabilir): `api.github.com`'dan yalnızca son sürüm
  numarası okunur; belge, dosya adı veya kişisel veri gönderilmez. Bu sırada GitHub, her web
  isteğinde olduğu gibi IP adresinizi görür. Güncelleme yalnızca siz Hakkında'da onayladıktan sonra
  `github.com`'dan indirilir, SHA-256 ile doğrulanır ve kurulur.
- Eksik harici programlar (LibreOffice, Ghostscript, Chromium tabanlı tarayıcı, Tesseract) işletim
  sisteminin paket yöneticisiyle (Windows: winget, macOS: Homebrew, Linux: apt/dnf) **yalnızca
  onayınızla** kurulur: masaüstü uygulaması bir kez sorar, seçiminizi Ayarlar › Harici programlar
  bölümünden değiştirebilirsiniz. Kurulum sırasında bildirim gösterilir; Papirus kendisi bir şey
  göndermez. Tarayıcı modunda hiçbir şey kurulmaz.
- Papirus bu bilgisayarda küçük bir tanılama kaydı tutar (veri klasöründe `logs/papirus.log`):
  açılış, harici program kurulumları ve güncellemeler. Belge adı veya içeriği içermez ve hiçbir
  yere gönderilmez; Hakkında › "Tanılama bilgisini kopyala" ile panoya alıp hata bildirimine
  yapıştırabilirsiniz.
- Office → PDF aracı, bilgisayarınızda **zaten kurulu olan LibreOffice**'i yerel olarak çalıştırır
  (Papirus LibreOffice'i içermez; eksikse onayınızla paket yöneticisiyle kurar); belgeler hiçbir yere yüklenmez
  ve LibreOffice her dönüştürmede, sonra silinen özel bir geçici profille açılır.
- PDF/A aracı, bilgisayarınızda **zaten kurulu olan Ghostscript**'i yerel olarak, `-dSAFER` korumasıyla
  çalıştırır (Papirus Ghostscript'i içermez; eksikse onayınızla paket yöneticisiyle kurar); belgeler hiçbir
  yere yüklenmez.
- HTML → PDF aracı, bilgisayarınızda **zaten kurulu olan Edge, Chrome veya Chromium**'u başsız
  (headless) modda ve her dönüştürmede silinen özel bir geçici profille çalıştırır (Papirus tarayıcı
  içermez, indirmez); sayfalar hiçbir yere yüklenmez. **Ağ kapalıdır**: tarayıcı ölü bir yerel
  proxy'ye yönlendirilir, hiçbir ad çözülmez ve yalnızca yerel kaynaklara izin veren bir içerik
  güvenlik ilkesi eklenir; uzak görseller, yazı tipleri ve betikler yüklenmez.
- OCR dilleri (isteğe bağlı): Türkçe ve İngilizce uygulamayla gelir. Ayarlar'da bir dilin yanındaki
  **İndir**'e tıklarsanız, yalnızca o dil dosyası için `raw.githubusercontent.com` üzerindeki resmi
  `tesseract-ocr/tessdata_fast` deposundan tek bir HTTPS `GET` isteği yapılır; belgeleriniz, dosya
  adlarınız veya ayarlarınız gönderilmez. Dosyanın boyutu ve SHA-256 değeri uygulamaya gömülü
  değerlerle doğrulanır; uyuşmazsa silinir. Dosya, veri klasörünüzdeki `tessdata` içinde durur ve
  **Kaldır** ile silinir. Hiçbir dil kendiliğinden indirilmez.
- Dijital imza aracı sertifika dosyanızı (.p12/.pfx) ve parolanızı yalnızca bilgisayarınızdaki yerel sunucuya gönderir; bellekte kullanılır, diske yazılmaz, kayda geçmez ve parola alanı istek gönderilir gönderilmez temizlenir. İmza doğrulama çevrimdışıdır. Yalnızca siz **RFC 3161 zaman damgası** seçeneğini açıp bir sunucu adresi girerseniz, bu araç o adrese imzanın özet değerini içeren tek bir istek gönderir (belgeniz değil); seçenek varsayılan olarak kapalıdır.
- Tema, dil ve güncelleme tercihi yalnızca bilgisayarınızda saklanır (yukarıdaki klasörler).
- Sorular için: <https://github.com/NidusByte-Tech/papirus/issues>
