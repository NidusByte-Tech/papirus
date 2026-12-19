"use strict";

/* ───────────── PDF → images: WebP, TIFF, BMP, GIF and colour modes ─────────────
   Loaded after app.js. The PNG/JPG controls and the format buttons are in index.html; this file
   shows the options that belong to the chosen format and adds them to the request (the single
   tool and the "images" batch operation). Fields are only sent when they matter, so PNG and JPG
   requests stay exactly what they were. */

state.settings.imageColor ||= "color";

const imgQuality = $("#img-quality");
const QUALITY_DEFAULTS = { jpg: 90, webp: 80, tiff: 90 };

function imgFormat() {
  return state.settings.imageFormat;
}

// The quality slider applies to JPG, WebP (lossy) and JPEG-compressed TIFF.
function imgUsesQuality() {
  const format = imgFormat();
  if (format === "jpg") return true;
  if (format === "webp") return !$("#img-lossless").checked;
  return format === "tiff" && $("#img-compression").value === "jpeg" && state.settings.imageColor !== "bw";
}

function imgSync() {
  const format = imgFormat();
  const tiff = format === "tiff";
  $("#img-threshold-field").hidden = state.settings.imageColor !== "bw";
  $("#img-lossless-row").hidden = format !== "webp";
  $("#img-compression-field").hidden = !tiff;
  $("#img-multipage-row").hidden = !tiff;
  $("#img-quality-field").hidden = !imgUsesQuality();
  $("#img-threshold-out").textContent = $("#img-threshold").value;
  $("#img-quality-out").textContent = imgQuality.value;
  if (!imgQuality.dataset.touched && QUALITY_DEFAULTS[format]) {
    imgQuality.value = String(QUALITY_DEFAULTS[format]);
    $("#img-quality-out").textContent = imgQuality.value;
  }
}

// The options as the endpoint (and the batch operation) know them.
function imgOptions() {
  const format = imgFormat();
  const options = {};
  if (state.settings.imageColor !== "color") options.color_mode = state.settings.imageColor;
  if (state.settings.imageColor === "bw") options.threshold = Number($("#img-threshold").value);
  if (imgQuality.dataset.touched && imgUsesQuality()) options.quality = Number(imgQuality.value);
  if (format === "webp" && $("#img-lossless").checked) options.lossless = true;
  if (format === "tiff") {
    options.compression = $("#img-compression").value;
    if (options.compression === "jpeg" && !options.quality) options.quality = Number(imgQuality.value);
    if ($("#img-multipage").checked) options.multipage = true;
  }
  return options;
}

imgQuality.addEventListener("input", () => {
  imgQuality.dataset.touched = "1";
  imgSync();
});
["#img-threshold", "#img-lossless", "#img-compression", "#img-multipage"].forEach((selector) => {
  $(selector).addEventListener("input", imgSync);
});

toolExtensions.images = {
  sync: imgSync,
  build(data) {
    Object.entries(imgOptions()).forEach(([key, value]) => data.append(key, String(value)));
  },
};
toolExtensions["batch:images"] = { options: imgOptions };

syncSettings();
