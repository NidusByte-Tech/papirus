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
    (r"İş akışına en az bir adım ekleyin\.", "Add at least one step to the workflow."),
    (r"Bu dosya geçerli bir Pavrelio dil paketi değil\.",
     "This file is not a valid Pavrelio language pack."),
    (r"Türkçe ve İngilizce uygulamanın içinde; bu kodla dil paketi eklenemez\.",
     "Turkish and English are built in; a language pack cannot use this code."),
    (r"Bu dil paketi uygulamayla birlikte gelir; silinemez\.",
     "This language pack comes with the app and cannot be deleted."),
    (r"Dil paketi bulunamadı\.", "Language pack not found."),
    (r"Dil paketi en fazla 4 MB olabilir\.", "A language pack can be at most 4 MB."),
    (r"Bir iş akışında en fazla (\d+) adım olabilir\.",
     r"A workflow can have at most \1 steps."),
    (r"Bu dönüşüm yalnızca ilk adım olabilir\.", "This conversion can only be the first step."),
    (r"PDF üretmeyen bir adım yalnızca son adım olabilir\.",
     "A step that does not produce a PDF can only be the last step."),
    (r"Güncellenecek en az bir belge bilgisi girin\.",
     "Enter at least one document property to update."),
    (r"Taramayı iyileştirmek için en az bir işlem seçin\.",
     "Select at least one clean-up step for the scan."),
    (r"Geçersiz boş sayfa hassasiyeti seçildi\.", "Invalid blank-page sensitivity."),
    (r"Geçersiz çıktı modu seçildi\.", "Invalid output mode."),
    (r"Geçersiz yön güveni\.", "Invalid orientation confidence."),
    (r"Tüm sayfalar boş görünüyor; en az bir sayfa kalmalı\.",
     "All pages look blank; at least one page must remain."),
    # Signatures (sign_visual.py, sign_digital.py, signature_image.py, trust_store.py).
    (r"İmza görseli okunamadı\. PNG veya JPG kullanın\.",
     "The signature image could not be read. Use a PNG or JPG."),
    (r"Görselde imza bulunamadı\.", "No signature was found in the image."),
    (r"Geçersiz imza rengi\.", "Invalid signature colour."),
    (r"İmza için bir ad yazın\.", "Type a name for the signature."),
    (r"İmza adı en fazla (\d+) karakter olabilir\.",
     r"The signature name can be at most \1 characters."),
    (r"Geçersiz imza kaynağı\.", "Invalid signature source."),
    (r"Geçersiz imza alanı\.", "Invalid signature area."),
    (r"İmzayı yerleştirmek için sayfada bir alan seçin\.",
     "Select an area on the page to place the signature."),
    (r"En fazla (\d+) imza alanı kullanılabilir\.",
     r"At most \1 signature areas can be used."),
    (r"İmza görseli eksik\.", "The signature image is missing."),
    (r"İmza görseli en fazla (\d+) MB olabilir\.",
     r"The signature image can be at most \1 MB."),
    (r"Sertifika dosyası açılamadı: parola yanlış veya dosya geçerli bir \.p12/\.pfx değil\.",
     "The certificate file could not be opened: the password is wrong or the file is not a "
     "valid .p12/.pfx."),
    (r"Sertifika dosyası \(\.p12 / \.pfx\) seçin\.", "Select a certificate file (.p12 / .pfx)."),
    (r"Sertifika dosyası en fazla 1 MB olabilir\.",
     "The certificate file can be at most 1 MB."),
    (r"İmza sertifikasının geçerlilik süresi dolmuş\.",
     "The signing certificate has expired."),
    (r"İmza sertifikası henüz geçerli değil\.", "The signing certificate is not valid yet."),
    (r"Geçersiz değişiklik izni seçildi\.", "Invalid change permission."),
    (r"Zaman damgası adresi geçersiz\. http:// veya https:// ile başlayan bir adres girin\.",
     "The timestamp address is invalid. Enter an address starting with http:// or https://."),
    (r"Zaman damgası alınamadı\. Adresi ve internet bağlantısını kontrol edin\.",
     "The timestamp could not be obtained. Check the address and your internet connection."),
    (r"Onay imzası dosyadaki ilk imza olmalıdır; bu PDF'te zaten imza var\.",
     "A certification signature must be the first signature in a file; this PDF already "
     "has signatures."),
    (r"Bu PDF onay imzasıyla değişikliklere kapatılmış; yeni imza eklenemez\.",
     "This PDF is locked against changes by a certification signature; no new signature "
     "can be added."),
    (r"PDF imzalanamadı\.", "The PDF could not be signed."),
    (r"Görünür imza için tek bir sayfa ve alan seçin\.",
     "Select a single page and area for a visible signature."),
    (r"Bu PDF'te dijital imza bulunamadı\.", "No digital signatures were found in this PDF."),
    (r"Dosya bir sertifika gibi görünmüyor\. \.cer, \.crt veya \.pem seçin\.",
     "The file does not look like a certificate. Select a .cer, .crt or .pem file."),
    (r"Dosyada özel anahtar var; yalnızca sertifika dosyası \(\.cer, \.crt, \.pem\) ekleyin\.",
     "The file contains a private key; only add certificate files (.cer, .crt, .pem)."),
    (r"En fazla (\d+) güvenilen sertifika eklenebilir\.",
     r"At most \1 trusted certificates can be added."),
    (r"Sertifika dosyası en fazla 256 KB olabilir\.",
     "The certificate file can be at most 256 KB."),
    (r"Sertifika kaydedilemedi\.", "The certificate could not be saved."),
    (r"Sertifika bulunamadı\.", "Certificate not found."),
    (r"Bu işlem yalnızca uygulamanın kendi penceresinden yapılabilir\.",
     "This action can only be made from the app's own window."),
    # PDF/A (ghostscript.py) and OCR language packs (ocr_languages.py).
    (r"PDF/A'ya dönüştürmek için Ghostscript gerekir ve bu bilgisayarda bulunamadı\.",
     "Converting to PDF/A needs Ghostscript, which was not found on this computer."),
    (r"Ghostscript (.+) çok eski; PDF/A için en az (.+) gerekir\.",
     r"Ghostscript \1 is too old; PDF/A needs at least \2."),
    (r"Bu dosya Ghostscript programı \(gs\) gibi görünmüyor\.",
     "This file does not look like the Ghostscript program (gs)."),
    (r"Bu dosya çalıştırılamadı veya Ghostscript sürümü doğrulanamadı\.",
     "This file could not be run or is not a working Ghostscript."),
    (r"Geçersiz PDF/A düzeyi seçildi\.", "Invalid PDF/A level."),
    (r"PDF/A dönüşümü başarısız oldu\.", "The PDF/A conversion failed."),
    (r"PDF/A dönüşümü süre aşımına uğradı; işlem durduruldu\.",
     "The PDF/A conversion took too long and was stopped."),
    (r"PDF/A çıktısı doğrulanamadı; bu yüzden dosya verilmedi\.",
     "The PDF/A output could not be verified, so no file was produced."),
    (r"Bu dil paketi bulunamadı\.", "This language pack was not found."),
    (r"Bu dil uygulamayla birlikte gelir; kaldırılamaz\.",
     "This language comes with the app and cannot be removed."),
    (r"Dil paketi indirilemedi\. İnternet bağlantısını denetleyin\.",
     "The language pack could not be downloaded. Check your internet connection."),
    (r"İndirilen dil paketi doğrulanamadı; dosya silindi\.",
     "The downloaded language pack could not be verified; the file was deleted."),
    (r"İndirilen dosya beklenenden büyük; indirme durduruldu\.",
     "The downloaded file is larger than expected; the download was stopped."),
    (r"Dil paketi kaydedilemedi\.", "The language pack could not be saved."),
    # Forms, flatten, comparison (forms_service.py, compare_service.py).
    (r"Bu PDF yalnızca XFA \(dinamik\) form içeriyor; bu biçim desteklenmiyor\.",
     "This PDF only contains an XFA (dynamic) form; that format is not supported."),
    (r"Bu PDF'te doldurulacak form alanı yok\.", "This PDF has no form fields to fill in."),
    (r"Bu PDF'te düzleştirilecek form alanı veya ek açıklama yok\.",
     "This PDF has no form fields or annotations to flatten."),
    (r"Bu PDF dijital imza içeriyor; değiştirmek imzaları geçersiz kılar\. "
     r"Devam etmek için onay verin\.",
     "This PDF contains digital signatures; changing it invalidates them. "
     "Confirm to continue."),
    (r"Geçersiz form değerleri\.", "Invalid form values."),
    (r"Form alanı bulunamadı: (.+)", r"Form field not found: \1"),
    (r"(.+) alanı en fazla (\d+) karakter olabilir\.",
     r"The field \1 can be at most \2 characters long."),
    (r"(.+) alanı için geçersiz seçenek\.", r"Invalid option for the field \1."),
    (r"Zorunlu alanlar boş: (.+)", r"Required fields are empty: \1"),
    (r"Geçersiz karşılaştırma modu seçildi\.", "Invalid comparison mode."),
    (r"Belgeler karşılaştırmak için çok büyük; sayfa aralığını daraltın\.",
     "The documents are too large to compare; narrow the page range."),
    (r"Karşılaştırılacak sayfa bulunamadı\.", "There are no pages to compare."),
    # Bookmarks, attachments and image formats (bookmarks_*.py, attachments_service.py,
    # image_formats.py).
    (r"Geçersiz yer imi listesi\.", "Invalid bookmark list."),
    (r"En fazla (\d+) yer imi kullanılabilir\.", r"At most \1 bookmarks can be used."),
    (r"Yer imleri en fazla (\d+) düzey iç içe olabilir\.",
     r"Bookmarks can be nested at most \1 levels deep."),
    (r"Yer imi başlığı boş olamaz\.", "A bookmark title cannot be empty."),
    (r"Geçersiz yer imi sayfası: (.+)", r"Invalid bookmark page: \1"),
    (r"Bu PDF'te başlık bulunamadı\.", "No headings were found in this PDF."),
    (r"Başlık taramak için sayfa aralığını (\d+) sayfayla sınırlayın\.",
     r"To scan for headings, limit the page range to \1 pages."),
    (r"Bu PDF'te zaten yer imi var; üzerine yazmak için seçeneği işaretleyin\.",
     "This PDF already has bookmarks; tick the option to replace them."),
    (r"Ekli dosya bulunamadı: (.+)", r"Attachment not found: \1"),
    (r"Tek seferde en fazla (\d+) dosya eklenebilir\.",
     r"You can attach at most \1 files at once."),
    (r"(.+): ekli dosya en fazla (\d+) MB olabilir\.",
     r"\1: an attached file can be at most \2 MB."),
    (r"Eklenen dosyaların toplamı en fazla (\d+) MB olabilir\.",
     r"The attached files can total at most \1 MB."),
    (r"Geçersiz ek bilgileri\.", "Invalid attachment details."),
    (r"Geçersiz ek ilişkisi seçildi\.", "Invalid attachment relationship."),
    (r"Bu ekli dosya adı zaten kullanılıyor: (.+)", r"This attachment name is already used: \1"),
    (r"Eklenecek, silinecek veya yeniden adlandırılacak bir şey yok\.",
     "There is nothing to add, delete or rename."),
    (r"Bu PDF'te ekli dosya yok\.", "This PDF has no attachments."),
    (r"En az bir ekli dosya seçin\.", "Select at least one attachment."),
    (r"Ekli dosya çıkarılamayacak kadar büyük\.", "The attachment is too large to extract."),
    (r"Ekli dosya okunamadı: (.+)", r"The attachment could not be read: \1"),
    (r"Geçersiz renk modu\.", "Invalid colour mode."),
    (r"Geçersiz görsel kalitesi\.", "Invalid image quality."),
    (r"Geçersiz TIFF sıkıştırması\.", "Invalid TIFF compression."),
    (r"Geçersiz eşik değeri\.", "Invalid threshold."),
    (r"Görsellerden en fazla (\d+) sayfa oluşturulabilir\.",
     r"At most \1 pages can be created from the images."),
    # Generic patterns last so the specific messages above win.
    (r"(.+) okunamadı\.", r"\1 could not be read."),
    # Annotate and Create form (editor tools)
    (r"Geçersiz düzenleme verisi\.", "Invalid editing data."),
    (r"Kaydedilecek bir değişiklik yok\.", "There is nothing to save."),
    (r"Kaydedilecek bir form değişikliği yok\.", "There is no form change to save."),
    (r"Açıklama bulunamadı: (.+)", r"Annotation not found: \1"),
    (r"Desteklenmeyen açıklama türü: (.+)", r"Unsupported annotation type: \1"),
    (r"Alan adı boş olamaz\.", "The field name cannot be empty."),
    (r"Geçersiz alan adı \(nokta ve denetim karakterleri kullanılamaz\): (.+)",
     r"Invalid field name (dots and control characters are not allowed): \1"),
    (r"Bu alan adı zaten kullanılıyor: (.+)", r"This field name is already in use: \1"),
    (r"Geçersiz veya yinelenen seçenek değeri: (.+)", r"Invalid or duplicate option value: \1"),
    (r"(.+) alanının varsayılan değeri geçersiz\.",
     r"The default value of the field \1 is invalid."),
    # HTML -> PDF (installed Chromium-based browser)
    (r"HTML dosyalarını PDF'e çevirmek için Chrome, Edge veya Chromium gibi bir tarayıcı gerekir "
     r"ve bu bilgisayarda bulunamadı\.",
     "Converting HTML files to PDF needs a browser such as Chrome, Edge or Chromium, which "
     "was not found on this computer."),
    (r"Bu dosya Chrome, Edge veya Chromium tarayıcısı gibi görünmüyor\.",
     "This file does not look like a Chrome, Edge or Chromium browser."),
    (r"Bu dosya çalıştırılamadı veya desteklenen \(112 ve üzeri\) bir Chromium sürümü değil\.",
     "This file could not be run or is not a supported Chromium version (112 or newer)."),
    (r"En az bir HTML dosyası veya ZIP seçin\.", "Select at least one HTML file or ZIP."),
    (r"Geçersiz HTML dönüştürme ayarı\.", "Invalid HTML conversion setting."),
    (r"Tek seferde en fazla (\d+) HTML girdisi dönüştürülebilir\.",
     r"You can convert at most \1 HTML inputs at once."),
    (r"(.+) desteklenen bir HTML girdisi değil \(HTML veya ZIP olmalı\)\.",
     r"\1 is not a supported HTML input (it must be HTML or ZIP)."),
    (r"(.+): bu dosya en fazla (\d+) MB olabilir\.",
     r"\1: this file can be at most \2 MB."),
    (r"(.+) çok büyük\.", r"\1 is too large."),
    (r"HTML dosyası okunamadı\.", "The HTML file could not be read."),
    (r"(.+): ZIP arşivi güvenli olmayan dosya yolları içeriyor\.",
     r"\1: the ZIP contains unsafe file paths."),
    (r"(.+): ZIP en fazla (\d+) dosya içerebilir\.",
     r"\1: a ZIP can contain at most \2 files."),
    (r"(.+): ZIP içeriği çok büyük\.", r"\1: the ZIP content is too large."),
    (r"(.+): ZIP sembolik bağlantı içeriyor\.", r"\1: the ZIP contains a symbolic link."),
    (r"(.+): parolalı ZIP dosyaları desteklenmiyor\.",
     r"\1: password-protected ZIP files are not supported."),
    (r"(.+): ZIP dosyası okunamadı\.", r"\1: the ZIP file could not be read."),
    (r"(.+): ZIP içindeki dosyalar açılamadı\.",
     r"\1: the files in the ZIP could not be unpacked."),
    (r"(.+): ZIP içinde HTML dosyası bulunamadı\.",
     r"\1: no HTML file was found in the ZIP."),
    (r"(.+): ZIP içinde birden fazla HTML dosyası var\. Dönüştürülecek dosyayı seçin\.",
     r"\1: the ZIP contains several HTML files. Choose the one to convert."),
    # content editor (edit_service.py)
    (r"Düzenlenecek metin satırı bulunamadı; sayfa değişmiş olabilir\.",
     "The text line to edit was not found; the page may have changed."),
    (r"Silinecek nesne bulunamadı; sayfa değişmiş olabilir\.",
     "The object to delete was not found; the page may have changed."),
    (r"Eklenen görsel okunamadı\. PNG veya JPEG kullanın\.",
     "The added image could not be read. Use PNG or JPEG."),
    (r"Eklenen görsel boyut sınırını aşıyor\.", "The added image is too large."),
    (r"En fazla 50 görsel eklenebilir\.", "At most 50 images can be added."),
    (r"(\d+)\. sayfanın içeriği güvenle işlenemedi; düzenleme yapılmadı\.",
     r"The content of page \1 could not be processed safely; nothing was edited."),
    (r"Düzenleme doğrulanamadı: silinen metin dosyada kalmış olabilir\. Dosya oluşturulmadı\.",
     "The edit could not be verified: deleted text may still be in the file. No file was created."),
    (r"Metin çok uzun\.", "The text is too long."),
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
    "iyilestirilmis": "cleaned",
    "imzali": "signed",
    "dijital-imzali": "digitally-signed",
    "dolduruldu": "filled",
    "duzlestirildi": "flattened",
    "dolduruldu-duzlestirildi": "filled-flattened",
    "karsilastirma": "comparison",
    "pdfa": "pdfa",
    "aciklamali": "annotated",
    "yer-imli": "bookmarked",
    "yer-imsiz": "unbookmarked",
    "ekli": "with-attachments",
    "eksiz": "without-attachments",
    "ekler": "attachments",
    "duzenlendi": "edited",
    "islenmis": "processed",
}


def _pack(lang: str):
    """The language pack of ``lang`` (not tr / en), or None."""
    if lang in SUPPORTED:
        return None
    from . import languages

    return languages.get(lang)


def language(value: str | None) -> str:
    """Pick the UI language from an ``X-Lang`` / ``Accept-Language`` value: ``tr``, ``en`` or the
    code of an installed language pack (``de``, ``pt-br`` ...); ``tr`` otherwise."""
    if not value:
        return "tr"
    tag = value.split(",", 1)[0].split(";", 1)[0].strip().lower().replace("_", "-")[:20]
    for candidate in (tag, tag.split("-", 1)[0]):
        if candidate in SUPPORTED or _pack(candidate) is not None:
            return candidate
    return "tr"


def english(lang: str) -> bool:
    """Whether server-side texts without a pack translation (reports, labels) use English:
    every language but Turkish."""
    return lang != "tr"


_STEP = re.compile(r"(\d+)\. adım: (.+)", re.DOTALL)
_GROUP_REF = re.compile(r"\\(\d+)")


def _expand(template: str, match: re.Match[str]) -> str:
    """``\\1`` group references of a pack translation (nothing else is special)."""
    return _GROUP_REF.sub(lambda ref: match.group(int(ref.group(1))) or "", template)


def translate(message: str, lang: str) -> str:
    if lang == "tr":
        return message
    pack = _pack(lang)
    step = _STEP.fullmatch(message)  # workflow errors: "2. adım: <any message>"
    if step:
        inner = translate(step.group(2), lang)
        template = (pack.server.get("step") if pack else None) or "Step {n}: {message}"
        return template.replace("{n}", step.group(1)).replace("{message}", inner)
    for pattern, replacement in _COMPILED:
        match = pattern.fullmatch(message)
        if match:
            translated = pack.errors.get(replacement) if pack else None
            if translated:
                return _expand(translated, match)
            return pattern.sub(replacement, message)
    return message


def english_templates() -> list[str]:
    """The English replacement texts, in order: the keys of a pack's ``errors``."""
    seen: dict[str, None] = {}
    for _pattern, replacement in _ERRORS:
        seen.setdefault(replacement, None)
    return list(seen)


def suffix_tags() -> set[str]:
    return set(_SUFFIXES)


def suffix(name: str, lang: str) -> str:
    if lang == "tr":
        return name
    english_name = _SUFFIXES.get(name, name)
    pack = _pack(lang)
    return (pack.suffixes.get(name) if pack else None) or english_name


def known_message(message: str) -> bool:
    step = _STEP.fullmatch(message)
    if step:
        return known_message(step.group(2))
    return any(pattern.fullmatch(message) for pattern, _ in _COMPILED)
