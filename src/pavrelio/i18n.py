"""English translations for user-facing backend messages.

Services raise errors in Turkish. When the UI runs in English it sends
``X-Lang: en`` and the API translates the message here, in one place.
"""

from __future__ import annotations

import re

SUPPORTED = {"tr", "en"}

# (Turkish pattern, English replacement). Patterns are full matches.
_ERRORS: list[tuple[str, str]] = [
    (r"(.+) bir PDF gibi görünmüyor\.", r"\1 does not look like a PDF."),
    (r"Dosya boyutu 2 GB sınırını aşıyor\.", "The file is larger than the 2 GB limit."),
    (r"(.+): dosya boyutu 2 GB sınırını aşıyor\.", r"\1: the file is larger than 2 GB."),
    (r"Bu araç en fazla (\d+) MB boyutundaki dosyalarla çalışır\.",
     r"This tool works with files up to \1 MB."),
    (r"Tek seferde en fazla (\d+) PDF birleştirilebilir\.", r"You can merge at most \1 PDFs."),
    (r"Sayfa düzenleyicide en fazla (\d+) PDF kullanılabilir\.",
     r"The page editor supports at most \1 PDFs."),
    (r"Tek seferde en fazla (\d+) görsel kullanılabilir\.", r"You can use at most \1 images."),
    (r"PDF dosyası boş\.", "The PDF file is empty."),
    (r"Dosya geçerli veya okunabilir bir PDF değil\.", "The file is not a valid, readable PDF."),
    (r"PDF dosyasında sayfa bulunamadı\.", "The PDF has no pages."),
    (r"Geçersiz dönüşüm modu seçildi\.", "Invalid conversion mode."),
    (r"Bu PDF parola korumalı\. Önce parolayı kaldırın\.",
     "This PDF is password protected. Remove the password first."),
    (r"Bu PDF parola korumalı değil\.", "This PDF is not password protected."),
    (r"Parola yanlış\. Lütfen tekrar deneyin\.", "Incorrect password. Please try again."),
    (r"Açma parolası boş olamaz\.", "The open password cannot be empty."),
    (r"Parola en fazla (\d+) karakter olabilir\.", r"Passwords can be at most \1 characters."),
    (r"PDF parola ile korunamadı\.", "The PDF could not be password protected."),
    (r"PDF parolası kaldırılamadı\.", "The password could not be removed."),
    (r"Birleştirmek için en az iki PDF seçin\.", "Select at least two PDFs to merge."),
    (r"Çıktıda en az bir sayfa olmalı\.", "The output must contain at least one page."),
    (r"En az bir PDF seçin\.", "Select at least one PDF."),
    (r"Yeni sayfa sırasını yazın\.", "Enter the new page order."),
    (r"Geçersiz sıra: (.+)\. Dosya numarasını '1:1-3' şeklinde yazın\.",
     r"Invalid order: \1. Use the form '1:1-3'."),
    (r"Geçersiz dosya numarası: (.+)", r"Invalid file number: \1"),
    (r"(\d+)\. dosya seçili değil\. Toplam (\d+) dosya var\.",
     r"File \1 is not selected. There are \2 files."),
    (r"Geçersiz döndürme açısı: (.+)", r"Invalid rotation angle: \1"),
    (r"Geçersiz sıkıştırma seviyesi seçildi\.", "Invalid compression level."),
    (r"PDF güvenli biçimde sıkıştırılamadı\.", "The PDF could not be compressed safely."),
    (r"Geçersiz JPEG kalitesi\.", "Invalid JPEG quality."),
    (r"Geçersiz kırpma modu seçildi\.", "Invalid crop mode."),
    (r"Geçersiz kenar boşluğu\.", "Invalid margin."),
    (r"Kırpmak için en az bir kenar boşluğu girin\.", "Enter at least one margin to crop."),
    (r"(\d+)\. sayfa bu kırpmayla ([\d.]+) × ([\d.]+) mm'den küçük kalır\.",
     r"Page \1 would be smaller than \2 × \3 mm with this crop."),
    (r"Kırpılacak içerik bulunamadı; seçili sayfalar boş görünüyor\.",
     "No content to crop was found; the selected pages look blank."),
    (r"Önizleme için PDF okunamadı\.", "The PDF could not be read for preview."),
    (r"(\d+)\. sayfa bulunamadı\.", r"Page \1 was not found."),
    (r"Sayfa aralığı boş olamaz\.", "The page range cannot be empty."),
    (r"Geçersiz sayfa aralığı: (.+)", r"Invalid page range: \1"),
    (r"(\d+)\. sayfa yok\. Bu dosyada toplam (\d+) sayfa var\.",
     r"There is no page \1. This file has \2 pages."),
    (r"En az bir sayfa grubu yazın\.", "Enter at least one page group."),
    (r"Sayfa numarası veya filigran seçin\.", "Choose page numbers or a watermark."),
    (r"Geçersiz numara konumu\.", "Invalid page number position."),
    (r"Geçersiz numara biçimi\.", "Invalid page number format."),
    (r"Geçersiz filigran rengi\.", "Invalid watermark colour."),
    (r"En az bir görsel seçin\.", "Select at least one image."),
    (r"Geçersiz sayfa ayarı\.", "Invalid page setting."),
    (r"(.+) okunabilir bir görsel değil\.", r"\1 is not a readable image."),
    (r"(.+) çok büyük bir görsel\.", r"\1 is too large."),
    (r"(.+) bir görsel gibi görünmüyor\.", r"\1 does not look like an image."),
    (r"Geçersiz görsel biçimi\.", "Invalid image format."),
    (r"Geçersiz çözünürlük\.", "Invalid resolution."),
    (r"Metin tanıma için Tesseract OCR bulunamadı\.", "Tesseract OCR was not found."),
    (r"Tesseract için yüklü dil paketi bulunamadı\.",
     "No Tesseract language data is installed."),
    (r"Metin tanıma başarısız oldu: (.+)", r"Text recognition failed: \1"),
    (r"Geçersiz çıkarma modu seçildi\.", "Invalid extraction mode."),
    (r"Bu PDF'te çıkarılacak görsel yok\.", "This PDF has no images to extract."),
    (r"Bu PDF'te çıkarılacak tablo yok\.", "This PDF has no tables to extract."),
    (r"Metin ve tablo çıkarma en fazla (\d+) MB dosyalarla çalışır; "
     r"görsel çıkarma 2 GB'a kadar çalışır\.",
     r"Text and table extraction works with files up to \1 MB; "
     "image extraction works up to 2 GB."),
    (r"Office dosyalarını PDF'e çevirmek için LibreOffice gerekir ve bu bilgisayarda "
     r"bulunamadı\.", "Converting Office files to PDF needs LibreOffice, which was not found "
     "on this computer."),
    (r"(.+) desteklenen bir Office biçimi değil\.",
     r"\1 is not a supported Office format."),
    (r"(.+): makro içeren biçimler desteklenmiyor\. Makrosuz kaydedip tekrar deneyin\.",
     r"\1: macro-enabled formats are not supported. Save without macros and try again."),
    (r"(.+) dosya içeriği uzantısıyla uyuşmuyor\.",
     r"\1: the file content does not match its extension."),
    (r"(.+): Office belgeleri en fazla (\d+) MB olabilir\.",
     r"\1: Office documents can be at most \2 MB."),
    (r"(.+) dönüştürülemedi\.", r"\1 could not be converted."),
    (r"(.+) dönüştürülürken süre aşıldı; işlem durduruldu\.",
     r"\1 took too long to convert and was stopped."),
    (r"Tek seferde en fazla (\d+) Office dosyası dönüştürülebilir\.",
     r"You can convert at most \1 Office files at once."),
    (r"En az bir Office dosyası seçin\.", "Select at least one Office file."),
    (r"Bu dosya LibreOffice programı \(soffice\) gibi görünmüyor\.",
     "This file does not look like the LibreOffice program (soffice)."),
    (r"Belirtilen dosya bulunamadı\. Tam dosya yolunu yazın\.",
     "The file was not found. Enter the full path of the file."),
    (r"Bu dosya çalıştırılamadı veya LibreOffice sürümü doğrulanamadı\.",
     "This file could not be run or is not a working LibreOffice."),
    (r"Ayar kaydedilemedi\.", "The setting could not be saved."),
    (r"Karartma, dosyanın tamamını bellekte işlediği için en fazla (\d+) MB boyutundaki "
     r"dosyalarla çalışır\.",
     r"Redaction works on the whole file in memory, so it only accepts files up to \1 MB."),
    (r"Karartılacak en az bir alan veya eşleşme seçin\.",
     "Select at least one area or match to redact."),
    (r"Geçersiz karartma alanı\.", "Invalid redaction area."),
    (r"Geçersiz karartma rengi\.", "Invalid redaction colour."),
    (r"En fazla (\d+) karartma alanı kullanılabilir\.",
     r"At most \1 redaction areas can be used."),
    (r"Aranacak en az bir kelime yazın veya hazır bir tür seçin\.",
     "Enter at least one word to search for or choose a preset."),
    (r"En fazla (\d+) arama terimi girilebilir\.", r"You can enter at most \1 search terms."),
    (r"Arama terimi en fazla (\d+) karakter olabilir\.",
     r"A search term can be at most \1 characters."),
    (r"Geçersiz hazır tür seçildi\.", "Invalid preset selected."),
    (r"Geçersiz düzenli ifade: (.+)", r"Invalid regular expression: \1"),
    (r"Düzenli ifade en fazla (\d+) karakter olabilir\.",
     r"A regular expression can be at most \1 characters."),
    (r"Bu düzenli ifade güvenli biçimde çalıştırılamaz "
     r"\(iç içe tekrarlar ve geri başvurular desteklenmez\)\.",
     "This regular expression cannot be run safely (nested repeats and back-references "
     "are not supported)."),
    (r"Düzenli ifade çok yavaş çalıştı ve durduruldu; daha basit bir ifade deneyin\.",
     "The regular expression ran too slowly and was stopped; try a simpler one."),
    (r"Düzenli ifade için belge metni çok büyük; sayfa aralığını daraltın\.",
     "The document text is too large for a regular expression; narrow the page range."),
    (r"Karartma doğrulanamadı: gizli içerik dosyadan tamamen kaldırılamadı, bu yüzden dosya "
     r"verilmedi\.",
     "Redaction could not be verified: the confidential content could not be removed "
     "completely, so no file was produced."),
    (r"(\d+)\. sayfanın içeriği güvenle işlenemedi; karartma yapılmadı\.",
     r"The content of page \1 could not be processed safely; nothing was redacted."),
    (r"Dosya bulunamadı\.", "File not found."),
    (r"Belge önizlemesi bulunamadı\.", "Document preview not found."),
    (r"Toplu işlem bulunamadı\.", "Batch job not found."),
    (r"Toplu işlem henüz bitmedi\.", "The batch job has not finished yet."),
    (r"Geçersiz toplu işlem seçildi\.", "Invalid batch operation."),
    (r"Geçersiz toplu işlem ayarları\.", "Invalid batch options."),
    (r"Toplu işlemde en fazla (\d+) dosya olabilir\.",
     r"A batch can contain at most \1 files."),
    (r"Toplu işlemin toplam boyutu en fazla (\d+) GB olabilir\.",
     r"The total size of a batch can be at most \1 GB."),
    (r"Toplu işlem kuyruğu dolu; birinin bitmesini bekleyin\.",
     "The batch queue is full; wait for one to finish."),
    (r"Bu dosya işlenemedi\.", "This file could not be processed."),
    (r"Güncellenecek en az bir belge bilgisi girin\.",
     "Enter at least one document property to update."),
    # Generic patterns last so the specific messages above win.
    (r"(.+) okunamadı\.", r"\1 could not be read."),
]
_COMPILED = [(re.compile(pattern), replacement) for pattern, replacement in _ERRORS]

_SUFFIXES = {
    "birlestirilmis": "merged",
    "duzenlenmis": "edited",
    "bolumler": "parts",
    "sikistirilmis": "compressed",
    "numarali": "stamped",
    "bilgiler": "info",
    "gorseller": "images",
    "gorsel": "image",
    "ocr": "ocr",
    "gorsellerden": "from-images",
    "korumali": "protected",
    "parolasiz": "unlocked",
    "onarildi": "repaired",
    "kirpildi": "cropped",
    "karartildi": "redacted",
    "metin": "text",
    "tablolar": "tables",
    "birlesik": "merged",
    "pdfler": "pdfs",
    "dondurulmus": "rotated",
}


def language(value: str | None) -> str:
    """Pick ``en`` or ``tr`` from an ``X-Lang`` / ``Accept-Language`` value."""
    if not value:
        return "tr"
    primary = value.split(",", 1)[0].split(";", 1)[0].strip().lower()[:2]
    return primary if primary in SUPPORTED else "tr"


def translate(message: str, lang: str) -> str:
    if lang != "en":
        return message
    for pattern, replacement in _COMPILED:
        if pattern.fullmatch(message):
            return pattern.sub(replacement, message)
    return message


def suffix(name: str, lang: str) -> str:
    return _SUFFIXES.get(name, name) if lang == "en" else name


def known_message(message: str) -> bool:
    return any(pattern.fullmatch(message) for pattern, _ in _COMPILED)
