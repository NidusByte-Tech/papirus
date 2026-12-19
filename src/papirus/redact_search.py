"""Finding sensitive text for redaction: terms, regular expressions and built-in presets.

Everything here works on plain strings (the text layer of a page, built by ``redact_engine``)
and returns character spans; mapping spans back to glyph boxes is the engine's job.

* Terms are matched literally, case-insensitively by default. The case folding is Turkish aware
  and deliberately lenient: ``i``, ``I``, ``ı`` and ``İ`` all fold to the same letter, so
  ``İSTANBUL``, ``Istanbul`` and ``ıstanbul`` are one word. For a redaction tool an extra match
  is a cheap mistake and a missed one is not.
* Presets (e-mail, phone, TC kimlik no, IBAN, card number, date) are written with bounded
  quantifiers and checked with the official validators (TC kimlik checksum, IBAN mod 97, Luhn),
  so random digit strings are not reported.
* A user supplied regular expression is untrusted code: it is parsed first (nested unbounded
  repeats and back-references are refused), and then it runs in a separate process that is
  killed after ``REGEX_TIMEOUT`` seconds, because Python's ``re`` cannot be interrupted.
"""

from __future__ import annotations

import multiprocessing
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass

from .errors import PdfToolError

MAX_TERMS = 200
MAX_TERM_LENGTH = 200
MAX_PATTERN_LENGTH = 300
MAX_SPANS_PER_TEXT = 5000
REGEX_TIMEOUT = 5.0  # seconds, for all user patterns on all pages together
MAX_REGEX_INPUT = 20_000_000  # characters sent to the regex process

PRESET_NAMES = ("email", "phone", "tckn", "iban", "card", "date")

_I_LETTERS = {"İ": "i", "I": "i", "ı": "i", "i": "i"}


# ───────────── Normalisation ─────────────

def fold_char(char: str) -> str:
    """Case-fold one character to exactly one character (so indexes stay aligned)."""
    if char in _I_LETTERS:
        return "i"
    lowered = char.lower()
    return lowered if len(lowered) == 1 else char


def fold(text: str) -> str:
    return "".join(fold_char(char) for char in text)


def normalize_term(term: str) -> str:
    """NFKC (ligatures, full-width forms), then NFC; whitespace runs become one space."""
    text = unicodedata.normalize("NFC", unicodedata.normalize("NFKC", term))
    return re.sub(r"\s+", " ", text).strip()


def squash(text: str) -> str:
    """Comparison form used by the verification step: folded, without any whitespace."""
    return re.sub(r"\s+", "", fold(unicodedata.normalize("NFKC", text)))


def mask(text: str) -> str:
    """A display form that does not reveal the match: first and last character stay."""
    visible = [char.isalnum() for char in text]
    last = max((i for i, flag in enumerate(visible) if flag), default=-1)
    first = visible.index(True) if True in visible else -1
    result = []
    for index, char in enumerate(text):
        keep = (not char.isalnum()) or index in (first, last) or char.isspace()
        result.append(char if keep else "•")
    return "".join(result)


# ───────────── Validators ─────────────

def valid_tckn(digits: str) -> bool:
    """Turkish national ID: 11 digits, first not 0, two checksum digits."""
    if len(digits) != 11 or not digits.isdigit() or digits[0] == "0":
        return False
    d = [int(char) for char in digits]
    tenth = ((d[0] + d[2] + d[4] + d[6] + d[8]) * 7 - (d[1] + d[3] + d[5] + d[7])) % 10
    return d[9] == tenth and d[10] == sum(d[:10]) % 10


_IBAN_LENGTHS = {
    "TR": 26, "DE": 22, "GB": 22, "FR": 27, "ES": 24, "IT": 27, "NL": 18, "BE": 16,
    "AT": 20, "CH": 21, "PL": 28, "PT": 25, "SE": 24, "NO": 15, "DK": 18, "FI": 18,
    "IE": 22, "GR": 27, "LU": 20, "CZ": 24, "HU": 28, "RO": 24, "BG": 22, "SA": 24,
    "AE": 23, "CY": 28, "HR": 21, "LT": 20, "LV": 21, "EE": 20, "SK": 24, "SI": 19,
}


def valid_iban(value: str) -> bool:
    """IBAN: country length (when known), and the ISO 7064 mod 97 check."""
    compact = re.sub(r"[ \-]", "", value).upper()
    if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{11,30}", compact):
        return False
    expected = _IBAN_LENGTHS.get(compact[:2])
    if expected is not None and len(compact) != expected:
        return False
    rearranged = compact[4:] + compact[:4]
    number = "".join(str(int(char, 36)) for char in rearranged)
    return int(number) % 97 == 1


def valid_luhn(digits: str) -> bool:
    if not digits.isdigit() or not 13 <= len(digits) <= 19:
        return False
    total = 0
    for index, char in enumerate(reversed(digits)):
        number = int(char)
        if index % 2 == 1:
            number *= 2
            if number > 9:
                number -= 9
        total += number
    return total % 10 == 0


# ───────────── Presets ─────────────

_SEP = r"[ .\-]?"
_EMAIL = re.compile(
    r"(?<![A-Za-z0-9._%+\-])[A-Za-z0-9._%+\-]{1,64}@"
    r"(?:[A-Za-z0-9\-]{1,63}\.){1,6}[A-Za-z]{2,24}(?![A-Za-z0-9])"
)
_PHONE_TR = re.compile(
    r"(?<![\d+])(?:(?:\+|00)90" + _SEP + r"\(?\d{3}\)?|0" + _SEP + r"\(?[2-5]\d{2}\)?|5\d{2})"
    + r"[ .\-]?\d{3}" + _SEP + r"\d{2}" + _SEP + r"\d{2}(?!\d)"
)
_PHONE_INTL = re.compile(r"(?<![\d+])\+[1-9]\d{0,2}(?:[ .\-]?\(?\d{1,5}\)?){2,6}(?!\d)")
_TCKN = re.compile(r"(?<!\d)[1-9]\d{10}(?!\d)")
_IBAN = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]{2}\d{2}(?:[ \-]?[A-Za-z0-9]){11,30}")
_CARD = re.compile(r"(?<!\d)\d(?:[ \-]?\d){12,18}(?!\d)")
_MONTHS = (
    "ocak|şubat|mart|nisan|mayıs|haziran|temmuz|ağustos|eylül|ekim|kasım|aralık|"
    "january|february|march|april|may|june|july|august|september|october|november|december"
)
_DATE = re.compile(
    r"(?<!\d)(?:(?:0?[1-9]|[12]\d|3[01])[./\-](?:0?[1-9]|1[0-2])[./\-](?:19|20)\d{2}"
    r"|(?:19|20)\d{2}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01]))(?!\d)"
    r"|(?<!\d)(?:0?[1-9]|[12]\d|3[01])\s(?:" + _MONTHS + r")\s(?:19|20)\d{2}(?!\d)",
    re.IGNORECASE,
)


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text)


def _regex_spans(pattern: re.Pattern, text: str, check: Callable[[str], bool] | None = None):
    for match in pattern.finditer(text):
        if match.end() > match.start() and (check is None or check(match.group())):
            yield match.start(), match.end()


def _iban_spans(text: str):
    """IBANs may be followed by more capital letters or digits that are not part of them
    (``... 13 26 SONRA``); the longest prefix that passes the mod 97 check is taken."""
    position = 0
    while True:
        match = _IBAN.search(text, position)
        if match is None:
            return
        positions = [
            match.start() + index for index, char in enumerate(match.group()) if char.isalnum()
        ]
        letters = "".join(text[p] for p in positions)
        found = None
        for length in range(min(len(letters), 34), 14, -1):
            if valid_iban(letters[:length]):
                found = positions[length - 1] + 1
                break
        if found is None:
            position = match.start() + 2
        else:
            yield match.start(), found
            position = found


def preset_spans(name: str, text: str) -> list[tuple[int, int]]:
    if name == "email":
        spans = list(_regex_spans(_EMAIL, text))
    elif name == "phone":
        spans = list(_regex_spans(_PHONE_TR, text))
        spans += _regex_spans(_PHONE_INTL, text, lambda value: 8 <= len(_digits(value)) <= 15)
    elif name == "tckn":
        spans = list(_regex_spans(_TCKN, text, valid_tckn))
    elif name == "iban":
        spans = list(_iban_spans(text))
    elif name == "card":
        spans = list(_regex_spans(_CARD, text, lambda value: valid_luhn(_digits(value))))
    elif name == "date":
        spans = list(_regex_spans(_DATE, text))
    else:
        raise PdfToolError("Geçersiz hazır tür seçildi.")
    merged: list[tuple[int, int]] = []
    for start, end in sorted(spans):
        if merged and start < merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return merged[:MAX_SPANS_PER_TEXT]


# ───────────── User regular expressions ─────────────

def _walk(parsed, inside_repeat: bool, constants) -> None:
    for opcode, argument in parsed:
        name = str(opcode)
        if name in ("GROUPREF", "GROUPREF_EXISTS"):
            raise PdfToolError(_UNSAFE)
        if name in ("MAX_REPEAT", "MIN_REPEAT", "POSSESSIVE_REPEAT"):
            low, high, body = argument
            unbounded = high == constants.MAXREPEAT or high > 100
            if unbounded and inside_repeat:
                raise PdfToolError(_UNSAFE)
            _walk(body, inside_repeat or unbounded, constants)
        elif name == "SUBPATTERN":
            _walk(argument[3], inside_repeat, constants)
        elif name in ("ATOMIC_GROUP",):
            _walk(argument, inside_repeat, constants)
        elif name == "BRANCH":
            for branch in argument[1]:
                _walk(branch, inside_repeat, constants)
        elif name in ("ASSERT", "ASSERT_NOT"):
            _walk(argument[1], inside_repeat, constants)


_UNSAFE = (
    "Bu düzenli ifade güvenli biçimde çalıştırılamaz "
    "(iç içe tekrarlar ve geri başvurular desteklenmez)."
)


def check_pattern(pattern: str, flags: int) -> None:
    """Refuse patterns that are invalid or that are the classic catastrophic shapes."""
    if len(pattern) > MAX_PATTERN_LENGTH:
        raise PdfToolError(f"Düzenli ifade en fazla {MAX_PATTERN_LENGTH} karakter olabilir.")
    try:
        re.compile(pattern, flags)
    except (re.error, RecursionError, OverflowError) as exc:
        raise PdfToolError(f"Geçersiz düzenli ifade: {pattern}") from exc
    try:
        import re._constants as constants
        import re._parser as parser

        parsed = parser.parse(pattern, flags)
    except (re.error, RecursionError, OverflowError, ImportError) as exc:
        raise PdfToolError(f"Geçersiz düzenli ifade: {pattern}") from exc
    _walk(parsed, False, constants)


def _regex_worker(connection, patterns, texts) -> None:  # runs in a child process
    try:
        compiled = [re.compile(pattern, flags) for pattern, flags in patterns]
        results = []
        for text in texts:
            spans: list[tuple[int, int, int]] = []
            for index, regex in enumerate(compiled):
                count = 0
                for match in regex.finditer(text):
                    if match.end() > match.start():
                        spans.append((index, match.start(), match.end()))
                        count += 1
                        if count >= MAX_SPANS_PER_TEXT:
                            break
            results.append(spans)
        connection.send(("ok", results))
    except BaseException as exc:  # reported to the parent, which turns it into a user message
        connection.send(("error", type(exc).__name__))
    finally:
        connection.close()


def run_user_regexes(
    patterns: list[tuple[str, int]], texts: list[str], timeout: float = REGEX_TIMEOUT
) -> list[list[tuple[int, int, int]]]:
    """Run ``patterns`` on every text in a throw-away process; per text a list of
    ``(pattern index, start, end)``. Raises a user-safe error on timeout."""
    if sum(len(text) for text in texts) > MAX_REGEX_INPUT:
        raise PdfToolError("Düzenli ifade için belge metni çok büyük; sayfa aralığını daraltın.")
    context = multiprocessing.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(
        target=_regex_worker, args=(sender, patterns, texts), daemon=True
    )
    try:
        process.start()
    except (OSError, RuntimeError, ImportError) as exc:
        raise PdfToolError(_TOO_SLOW) from exc
    sender.close()
    try:
        if not receiver.poll(timeout):
            raise PdfToolError(_TOO_SLOW)
        try:
            status, payload = receiver.recv()
        except (EOFError, OSError) as exc:
            raise PdfToolError(_TOO_SLOW) from exc
    finally:
        if process.is_alive():
            process.kill()
        process.join(2)
        receiver.close()
    if status != "ok":
        raise PdfToolError(_TOO_SLOW)
    return payload


_TOO_SLOW = "Düzenli ifade çok yavaş çalıştı ve durduruldu; daha basit bir ifade deneyin."


# ───────────── Search specification ─────────────

@dataclass(frozen=True)
class SearchSpec:
    terms: tuple[str, ...]
    case_insensitive: bool = True
    whole_word: bool = False
    regex: bool = False
    presets: tuple[str, ...] = ()

    @property
    def empty(self) -> bool:
        return not self.terms and not self.presets


def parse_spec(
    terms: str | list[str] | None,
    *,
    case_insensitive: bool = True,
    whole_word: bool = False,
    regex: bool = False,
    presets: str | list[str] | None = None,
) -> SearchSpec:
    """Validate the user's input (terms one per line, presets by name)."""
    lines = terms.splitlines() if isinstance(terms, str) else list(terms or [])
    cleaned: list[str] = []
    for line in lines:
        text = line.strip() if regex else normalize_term(line)
        if not text or text in cleaned:
            continue
        if len(text) > MAX_TERM_LENGTH:
            raise PdfToolError(f"Arama terimi en fazla {MAX_TERM_LENGTH} karakter olabilir.")
        cleaned.append(text)
    if len(cleaned) > MAX_TERMS:
        raise PdfToolError(f"En fazla {MAX_TERMS} arama terimi girilebilir.")
    if isinstance(presets, str):
        names = [part.strip().lower() for part in presets.split(",") if part.strip()]
    else:
        names = [str(part).strip().lower() for part in presets or []]
    for name in names:
        if name not in PRESET_NAMES:
            raise PdfToolError("Geçersiz hazır tür seçildi.")
    spec = SearchSpec(
        tuple(cleaned), bool(case_insensitive), bool(whole_word), bool(regex),
        tuple(dict.fromkeys(names)),
    )
    if spec.empty:
        raise PdfToolError("Aranacak en az bir kelime yazın veya hazır bir tür seçin.")
    if spec.regex:
        for pattern in spec.terms:
            check_pattern(_regex_source(spec, pattern), _regex_flags(spec))
    return spec


def _regex_flags(spec: SearchSpec) -> int:
    return re.IGNORECASE if spec.case_insensitive else 0


def _regex_source(spec: SearchSpec, pattern: str) -> str:
    return rf"(?<!\w)(?:{pattern})(?!\w)" if spec.whole_word else pattern


def _is_word_char(char: str) -> bool:
    return char.isalnum() or char == "_"


def _literal_spans(text: str, term: str, whole_word: bool) -> list[tuple[int, int]]:
    spans = []
    start = 0
    while True:
        index = text.find(term, start)
        if index < 0:
            return spans
        end = index + len(term)
        if not whole_word or (
            (index == 0 or not _is_word_char(text[index - 1]))
            and (end >= len(text) or not _is_word_char(text[end]))
        ):
            spans.append((index, end))
        start = index + 1


def _merge(spans: list[tuple[int, int, str]]) -> list[tuple[int, int, str]]:
    """Overlapping or touching hits become one (the first label wins)."""
    merged: list[tuple[int, int, str]] = []
    for start, end, label in sorted(spans, key=lambda item: (item[0], -item[1])):
        if merged and start < merged[-1][1]:
            previous = merged[-1]
            if end > previous[1]:
                merged[-1] = (previous[0], end, previous[2])
        else:
            merged.append((start, end, label))
    return merged


def find_spans(
    spec: SearchSpec, texts: list[str]
) -> list[list[tuple[int, int, str]]]:
    """Spans ``(start, end, label)`` per text. ``texts`` hold line breaks as ``\\n``; literal
    terms may match across a line break (the break counts as a space), regular expressions and
    presets see the line structure."""
    results: list[list[tuple[int, int, str]]] = [[] for _ in texts]
    if spec.terms and not spec.regex:
        terms = [
            fold(term) if spec.case_insensitive else term for term in spec.terms
        ]
        for slot, text in zip(results, texts, strict=True):
            flat = text.replace("\n", " ")
            haystack = fold(flat) if spec.case_insensitive else flat
            for term, raw in zip(terms, spec.terms, strict=True):
                for start, end in _literal_spans(haystack, term, spec.whole_word):
                    slot.append((start, end, "term:" + raw))
    if spec.terms and spec.regex:
        patterns = [(_regex_source(spec, pattern), _regex_flags(spec)) for pattern in spec.terms]
        per_text = run_user_regexes(patterns, texts)
        for slot, found in zip(results, per_text, strict=True):
            slot.extend((start, end, "regex:" + spec.terms[i]) for i, start, end in found)
    for name in spec.presets:
        for slot, text in zip(results, texts, strict=True):
            # numbers and dates may wrap onto the next line: a line break counts as a space
            flat = text.replace("\n", " ")
            slot.extend((start, end, name) for start, end in preset_spans(name, flat))
    return [_merge(spans) for spans in results]
