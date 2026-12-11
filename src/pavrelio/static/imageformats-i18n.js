"use strict";

/* UI strings of the extra PDF → images formats (WebP, TIFF, BMP, GIF) and colour modes. Merged into
   MESSAGES from i18n.js, which must be loaded first; they replace the PNG/JPG-only texts. */
Object.assign(MESSAGES.tr, {
  "images.description": "Sayfaları PNG, JPG, WebP, TIFF, BMP veya GIF olarak dışa aktar. Birden fazla sayfa ZIP içinde kaydedilir; TIFF için tek bir çok sayfalı dosya da seçilebilir.",
  "images.formatHelp": "PNG kayıpsızdır; JPG ve WebP daha küçük dosya üretir. TIFF taramalar ve arşiv için, GIF basit 256 renkli görseller içindir.",
  "images.color": "Renk modu",
  "images.colorColor": "Renkli",
  "images.colorGray": "Gri tonlama",
  "images.colorBw": "Siyah-beyaz",
  "images.threshold": "Siyah-beyaz eşiği",
  "images.quality": "Kalite",
  "images.compression": "TIFF sıkıştırması",
  "images.compressionNone": "Sıkıştırma yok",
  "images.compressionHelp": "Siyah-beyaz (1 bit) sayfalarda otomatik olarak CCITT G4 kullanılır.",
  "images.lossless": "Kayıpsız WebP",
  "images.multipage": "Tüm sayfaları tek bir çok sayfalı TIFF dosyasında topla",
});

Object.assign(MESSAGES.en, {
  "images.description": "Export pages as PNG, JPG, WebP, TIFF, BMP or GIF. Several pages are saved in a ZIP archive; for TIFF you can also choose one multi-page file.",
  "images.formatHelp": "PNG is lossless; JPG and WebP give smaller files. TIFF suits scans and archives; GIF is for simple 256-colour images.",
  "images.color": "Colour mode",
  "images.colorColor": "Colour",
  "images.colorGray": "Greyscale",
  "images.colorBw": "Black & white",
  "images.threshold": "Black & white threshold",
  "images.quality": "Quality",
  "images.compression": "TIFF compression",
  "images.compressionNone": "No compression",
  "images.compressionHelp": "Black and white (1-bit) pages automatically use CCITT G4.",
  "images.lossless": "Lossless WebP",
  "images.multipage": "Put all pages into one multi-page TIFF file",
});
