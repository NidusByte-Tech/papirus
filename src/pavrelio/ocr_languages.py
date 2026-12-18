"""Opt-in OCR language packs (``tessdata_fast`` files from the official Tesseract repository).

Pavrelio bundles only English, Turkish and the orientation data. Other languages are downloaded
**only when the user clicks one in Settings**, one file at a time:

* from ``raw.githubusercontent.com/tesseract-ocr/tessdata_fast/<pinned commit>/<code>.traineddata``
  over HTTPS (redirects only to GitHub's own file hosts),
* checked against the size and SHA-256 pinned in this file (the catalog below), so a changed or
  tampered file is rejected and deleted,
* stored in ``<data folder>/tessdata`` and removable again.

Nothing about the user's documents is ever sent; the only request is "GET this language file".
The catalog below was produced by downloading each file at the pinned commit once and hashing it.
"""

from __future__ import annotations

import contextlib
import hashlib
import logging
import os
import re
import threading
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from . import __version__
from .errors import PdfToolError
from .paths import data_dir

log = logging.getLogger("pavrelio.ocr_languages")

REPOSITORY = "https://github.com/tesseract-ocr/tessdata_fast"
PINNED_COMMIT = "87416418657359cb625c412a48b6e1d6d41c29bd"  # tessdata_fast, 2024-08-01
URL_TEMPLATE = (
    "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/"
    + PINNED_COMMIT + "/{code}.traineddata"
)
ALLOWED_HOSTS = {
    "raw.githubusercontent.com", "media.githubusercontent.com", "objects.githubusercontent.com",
}
BUNDLED = ("eng", "tur", "osd")  # shipped with the app; never downloaded or removed
TIMEOUT = 30.0  # seconds per network read
CHUNK = 64 * 1024

UNKNOWN_MESSAGE = "Bu dil paketi bulunamadı."
BUNDLED_MESSAGE = "Bu dil uygulamayla birlikte gelir; kaldırılamaz."
DOWNLOAD_FAILED = "Dil paketi indirilemedi. İnternet bağlantısını denetleyin."
VERIFY_FAILED = "İndirilen dil paketi doğrulanamadı; dosya silindi."
TOO_BIG = "İndirilen dosya beklenenden büyük; indirme durduruldu."
NOT_SAVED = "Dil paketi kaydedilemedi."
CANCELLED = "İndirme iptal edildi."


@dataclass(frozen=True)
class Language:
    code: str
    tr: str
    en: str
    size: int  # exact byte size of the pinned file
    sha256: str


_ROWS = (
    ("ara", "Arapça", "Arabic", 1432056,
     "e3206d3dc87fd50c24a0fb9f01838615911d25168f4e64415244b67d2bb3e729"),
    ("aze", "Azerice", "Azerbaijani", 3524799,
     "a365310848aecb739f19369cb3831d4660fcd9345d798e91a3042455f9ccc9f0"),
    ("bul", "Bulgarca", "Bulgarian", 1675212,
     "aebc9b0fcc8cfaf8a9f38a02bb7b85052bd850744696a2c11cf0081820e5b21e"),
    ("cat", "Katalanca", "Catalan", 1146012,
     "250db73cd5b380d2798581295dc12f20d0828cdb335a65d833d12dfdbf57117d"),
    ("chi_sim", "Çince (Basitleştirilmiş)", "Chinese (Simplified)", 2469156,
     "a5fcb6f0db1e1d6d8522f39db4e848f05984669172e584e8d76b6b3141e1f730"),
    ("chi_tra", "Çince (Geleneksel)", "Chinese (Traditional)", 2366642,
     "529c5b5797d64b126065cd55f2bb4c7fd7b15790798091b1ff259941a829330b"),
    ("hrv", "Hırvatça", "Croatian", 4103348,
     "9e515d9832ce259dbab550b1cc6b998f8b929faf2edacaaca981b05adb130571"),
    ("ces", "Çekçe", "Czech", 3795684,
     "934bcaf97ef3348413263331131c9fa7f55f30db333c711929c124fb635f7e1b"),
    ("dan", "Danca", "Danish", 2580059,
     "acb1fd074487a31d1294fcdfd7d7c673467ffd8aeacb2ccd61ebcbf04eb4e2fa"),
    ("nld", "Felemenkçe", "Dutch", 6050296,
     "ced0e5e046a84c908a6aa7accbef9a232c4a5d9a8276691b81c6ee64d02963f6"),
    ("fil", "Filipince", "Filipino", 1841715,
     "2b17f68014ab44b88b5e2334ebcd0ce0090d9af7c6fbef6fab22e0bbd9a934dd"),
    ("fin", "Fince", "Finnish", 7865732,
     "61a04cd62b507c3d9ae0e1cda399e6715ebf49dea9df47897c8acdcd3bd3e13c"),
    ("fra", "Fransızca", "French", 1130365,
     "ced037562e8c80c13122dece28dd477d399af80911a28791a66a63ac1e3445ca"),
    ("deu", "Almanca", "German", 1525436,
     "19d219bbb6672c869d20a9636c6816a81eb9a71796cb93ebe0cb1530e2cdb22d"),
    ("ell", "Yunanca", "Greek", 1419514,
     "4fba8a0b461038d51f1c20d043d4f2ac38c4e778f1b90830847f7bd8fa3ba726"),
    ("heb", "İbranice", "Hebrew", 961404,
     "11f9e43ab227f786352a50f75c94c2e9906f1baba86d93276da19da7ce0904db"),
    ("hin", "Hintçe", "Hindi", 1122751,
     "4c73ffc59d497c186b19d1e90f5d721d678ea6b2e277b719bee4e2af12271825"),
    ("hun", "Macarca", "Hungarian", 5296273,
     "35067e7cfe102dcdc953f9a758fdfaa6296b17a1ee6d874ee780fa306430b9fb"),
    ("ind", "Endonezce", "Indonesian", 1122661,
     "69786901da87ab8766c1ea7fbb10b28f2110c14da3f6c8f2735df131fba95d88"),
    ("ita", "İtalyanca", "Italian", 2701314,
     "b8f89e1e785118dac4d51ae042c029a64edb5c3ee42ef73027a6d412748d8827"),
    ("jpn", "Japonca", "Japanese", 2471260,
     "1f5de9236d2e85f5fdf4b3c500f2d4926f8d9449f28f5394472d9e8d83b91b4d"),
    ("kor", "Korece", "Korean", 1677415,
     "6b85e11d9bbf07863b97b3523b1b112844c43e713df8b66418a081fd1060b3b2"),
    ("kmr", "Kürtçe (Kurmancî)", "Kurdish (Kurmanji)", 3568615,
     "a3ef2daa828399ca8d6ae69edfa21ed21aa5abb3f868e2024d3235406312e7b6"),
    ("lav", "Letonca", "Latvian", 2717247,
     "7d9eaf22254b381f18b806cd6cb647862a397a7221adbce3e22cc421793a8847"),
    ("lit", "Litvanca", "Lithuanian", 3154896,
     "1e383df5b055583bc01cb5764ecdf74c540753f2cb3f8205e7105361da4bc989"),
    ("msa", "Malayca", "Malay", 1747801,
     "e41a3e5febfec50c90371eb1cbb17a48b10cad387900e3420b1f134c1b766cba"),
    ("nor", "Norveççe", "Norwegian", 3610079,
     "0451eb4f8049ae78196806bf878a389a2f40f1386fe038568cf4441226ba6ef2"),
    ("fas", "Farsça", "Persian", 431500,
     "db1c0a91208aff00d3cf1ed2c1d23f76419afd5f024688b4f71adc3f2ce4a505"),
    ("pol", "Lehçe", "Polish", 4765518,
     "c4476cdbc0e33d898d32345122b7be1cbf85ace15f920f06c7714756e1ef79b2"),
    ("por", "Portekizce", "Portuguese", 1982756,
     "c4932b937207a9514b7514d518b931a99938c02a28a5a5a553f8599ed58b7deb"),
    ("ron", "Romence", "Romanian", 2376323,
     "9adfde6b51ba4b97efd10ea37c3070fd3fc2bad7815e81f5c3c198cd96216cc9"),
    ("rus", "Rusça", "Russian", 3861738,
     "e16e5e036cce1d9ec2b00063cf8b54472625b9e14d893a169e2b0dedeb4df225"),
    ("srp", "Sırpça", "Serbian", 2149931,
     "aa41ae3d9cc705e60d398ab38a5c3cc8b772c0d420c7d4f0859beb13d0e321b6"),
    ("slk", "Slovakça", "Slovak", 4427661,
     "fbcc400a9c74c6a13d922fcb1211b655d1b165387b675ed75cd2dbd756b974a5"),
    ("slv", "Slovence", "Slovenian", 3003829,
     "b937632c17ce5fdf20535d25feec044da10a0c4c8234f4302d5606fd671cf60d"),
    ("spa", "İspanyolca", "Spanish", 2294433,
     "6f2e04d02774a18f01bed44b1111f2cd7f3ba7ac9dc4373cd3f898a40ea6b464"),
    ("swe", "İsveççe", "Swedish", 4167034,
     "f7304988d41f833efebcc2d529df54b1903ecebbc3da1faabd19a0fddd4fe586"),
    ("tha", "Tayca", "Thai", 1072600,
     "294227cc2d1292b0acb28d61d4115c88252b96d466ca90b417cf4cf0c67bf07c"),
    ("ukr", "Ukraynaca", "Ukrainian", 3825102,
     "d59e53e2bded32f4445f124b4b00240fcac7e8044c003ab822ccb94f0b3db59b"),
    ("urd", "Urduca", "Urdu", 1398718,
     "62e8250ce2a994106e313a82e26a516a39e2cf159d0ce3c5b5008387fd0d555f"),
    ("vie", "Vietnamca", "Vietnamese", 531275,
     "79df64caf7bcfb2a27df5042ecb6121e196eada34da774956995747636d5bfa1"),
)

CATALOG: dict[str, Language] = {row[0]: Language(*row) for row in _ROWS}


# ───────────── Where the files live ─────────────

CODE_RE = re.compile(r"[a-z][a-z_]{2,15}")


def user_dir(create: bool = False) -> Path:
    path = data_dir() / "tessdata"
    if create:
        path.mkdir(parents=True, exist_ok=True)
    return path


def user_file(code: str) -> Path:
    if not CODE_RE.fullmatch(code):
        raise PdfToolError(UNKNOWN_MESSAGE)
    return user_dir() / f"{code}.traineddata"


def installed_codes() -> set[str]:
    """Codes of the user-installed language files (any non-empty ``<code>.traineddata``)."""
    try:
        return {
            path.name[: -len(".traineddata")]
            for path in user_dir().glob("*.traineddata")
            if CODE_RE.fullmatch(path.name[: -len(".traineddata")])
            and path.is_file() and path.stat().st_size > 0
        }
    except OSError:
        return set()


# ───────────── Download ─────────────

class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    """Follow redirects only to HTTPS URLs on GitHub's own file hosts."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def check_url(url: str) -> None:
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or (parts.hostname or "").lower() not in ALLOWED_HOSTS:
        raise urllib.error.URLError("blocked URL")


def _open(url: str, timeout: float = TIMEOUT):
    """Open ``url`` (HTTPS, allowed host) and return the response. Replaced in tests."""
    check_url(url)
    request = urllib.request.Request(
        url, headers={"User-Agent": f"Pavrelio/{__version__}", "Accept": "application/octet-stream"}
    )
    opener = urllib.request.build_opener(_SafeRedirect())
    response = opener.open(request, timeout=timeout)
    check_url(response.geturl())  # the final address, after any redirect
    return response


_lock = threading.Lock()
_jobs: dict[str, dict[str, object]] = {}  # code -> {"state", "downloaded", "total", "error"}
_cancel: dict[str, threading.Event] = {}


class _Cancelled(Exception):
    pass


def _set(code: str, **values: object) -> None:
    with _lock:
        _jobs.setdefault(code, {}).update(values)


def _download(language: Language, cancel: threading.Event) -> None:
    code = language.code
    target = user_file(code)
    temp: Path | None = None
    try:
        user_dir(create=True)
        temp = target.with_name(f".{code}-{os.getpid()}-{threading.get_ident()}.part")
        digest = hashlib.sha256()
        received = 0
        response = _open(URL_TEMPLATE.format(code=code))
        try:
            declared = response.headers.get("Content-Length", "") if response.headers else ""
            if declared.isdigit() and int(declared) > language.size:
                raise OverflowError
            with open(temp, "wb") as stream:
                while True:
                    if cancel.is_set():
                        raise _Cancelled
                    chunk = response.read(CHUNK)
                    if not chunk:
                        break
                    received += len(chunk)
                    if received > language.size:
                        raise OverflowError
                    digest.update(chunk)
                    stream.write(chunk)
                    _set(code, downloaded=received)
        finally:
            with contextlib.suppress(Exception):
                response.close()
        if received != language.size or digest.hexdigest() != language.sha256:
            log.warning("Language pack %s failed verification", code)
            raise ValueError
        os.replace(temp, target)
        temp = None
        _set(code, state="installed", error=None, downloaded=language.size)
    except _Cancelled:
        _set(code, state="idle", error=None, downloaded=0)
    except OverflowError:
        _set(code, state="error", error=TOO_BIG, downloaded=0)
    except ValueError:
        _set(code, state="error", error=VERIFY_FAILED, downloaded=0)
    except OSError as exc:
        if isinstance(exc, (urllib.error.URLError, TimeoutError)):
            log.warning("Language pack %s download failed: %s", code, exc)
            _set(code, state="error", error=DOWNLOAD_FAILED, downloaded=0)
        else:
            log.warning("Language pack %s could not be saved: %s", code, exc)
            _set(code, state="error", error=NOT_SAVED, downloaded=0)
    except Exception as exc:  # noqa: BLE001 - http.client errors and the like
        log.warning("Language pack %s download failed: %s", code, exc)
        _set(code, state="error", error=DOWNLOAD_FAILED, downloaded=0)
    finally:
        if temp is not None:
            with contextlib.suppress(OSError):
                temp.unlink()
        with _lock:
            _cancel.pop(code, None)


def start_download(code: str) -> dict[str, object]:
    """Start downloading ``code`` in the background (idempotent); returns its current state."""
    language = CATALOG.get(code)
    if language is None:
        raise PdfToolError(UNKNOWN_MESSAGE)
    with _lock:
        job = _jobs.get(code, {})
        running = job.get("state") == "downloading"
        if not running and code not in installed_codes():
            event = threading.Event()
            _cancel[code] = event
            _jobs[code] = {"state": "downloading", "downloaded": 0, "total": language.size,
                           "error": None}
            threading.Thread(
                target=_download, args=(language, event), daemon=True, name=f"tessdata-{code}"
            ).start()
    return language_state(code)


def remove(code: str) -> None:
    """Remove a user-installed language, or cancel its running download."""
    if code in BUNDLED:
        raise PdfToolError(BUNDLED_MESSAGE)
    if code not in CATALOG and code not in installed_codes():
        raise PdfToolError(UNKNOWN_MESSAGE)
    with _lock:
        event = _cancel.get(code)
    if event is not None:
        event.set()
    path = user_file(code)
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        raise PdfToolError(NOT_SAVED) from exc
    with _lock:
        if _jobs.get(code, {}).get("state") != "downloading":
            _jobs.pop(code, None)


def language_state(code: str) -> dict[str, object]:
    language = CATALOG.get(code)
    with _lock:
        job = dict(_jobs.get(code, {}))
    installed = code in installed_codes()
    state = "installed" if installed else str(job.get("state") or "idle")
    if installed and job.get("state") == "downloading":
        state = "downloading"
    total = language.size if language else 0
    downloaded = int(job.get("downloaded") or 0)
    return {
        "code": code, "state": state, "installed": installed and state != "downloading",
        "downloaded": downloaded, "total": total,
        "progress": round(min(1.0, downloaded / total), 3) if total and state == "downloading"
        else (1.0 if installed else 0.0),
        "error": job.get("error") if state == "error" else None,
    }


def catalog_status(lang: str = "tr") -> list[dict[str, object]]:
    """The catalog for the Settings dialog, with each language's install / download state."""
    rows = []
    for code, language in sorted(CATALOG.items(), key=lambda item: item[1].en.lower()):
        row = language_state(code)
        row.update({
            "name": language.en if lang != "tr" else language.tr,
            "name_tr": language.tr, "name_en": language.en, "size": language.size,
        })
        rows.append(row)
    return rows
