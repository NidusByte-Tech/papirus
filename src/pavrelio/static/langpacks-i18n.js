"use strict";

/* UI strings of language packs (#40). Merged into MESSAGES from i18n.js, which must be loaded first. */
Object.assign(MESSAGES.tr, {
  "langpack.title": "Dil paketleri",
  "langpack.help": "Türkçe ve İngilizce uygulamanın içindedir. Başka diller dil paketi olarak gelir: bir .json dosyasını içe aktar ya da çeviri şablonunu indirip kendi dilini çevir. Paketteki eksik metinler İngilizce görünür.",
  "langpack.add": "Dil paketi içe aktar",
  "langpack.template": "Çeviri şablonunu indir",
  "langpack.builtin": "Uygulamayla gelir",
  "langpack.user": "İçe aktarıldı",
  "langpack.overrides": "İçe aktarıldı · yerleşik paketin yerine geçer",
  "langpack.coverage": "%{percent} çevrildi",
  "langpack.remove": "Sil",
  "langpack.none": "Yüklü dil paketi yok.",
  "langpack.installed": "“{name}” dil paketi yüklendi.",
  "langpack.removed": "Dil paketi silindi.",
  "langpack.error": "Dil paketi yüklenemedi.",
  "langpack.templateName": "pavrelio-ceviri-sablonu",
});

Object.assign(MESSAGES.en, {
  "langpack.title": "Language packs",
  "langpack.help": "Turkish and English are built in. Other languages come as language packs: import a .json file, or download the translation template and translate it into your language. Texts a pack lacks are shown in English.",
  "langpack.add": "Import language pack",
  "langpack.template": "Download translation template",
  "langpack.builtin": "Comes with the app",
  "langpack.user": "Imported",
  "langpack.overrides": "Imported · replaces the built-in pack",
  "langpack.coverage": "{percent}% translated",
  "langpack.remove": "Delete",
  "langpack.none": "No language packs installed.",
  "langpack.installed": "Language pack “{name}” installed.",
  "langpack.removed": "Language pack deleted.",
  "langpack.error": "The language pack could not be loaded.",
  "langpack.templateName": "pavrelio-translation-template",
});
