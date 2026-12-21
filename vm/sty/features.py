"""Writing-style features (PRD STY-1, docs/CONTRACT.md §5.1).

Pure code, no model, no I/O. The app (desktop/src-tauri/src/sty/) turns these into
per-person baselines and flags (STY-3). The features describe *how* a mail is written,
never what it says, and no personality judgement is derived from them (STY-4).

Definitions (all values are floats; 0.0 when undefined, e.g. an empty body):
- char_len          characters of the stripped body
- word_count        runs of letters/digits (niqqud, harakat and tatweel ignored)
- avg_sentence_len  words per sentence; sentences end at . ! ? ؟ or a newline.
                    The greeting line and the sign-off lines are left out, so they
                    don't drag down the average of a formal writer.
- newline_rate, punct_rate, exclaim_rate, question_rate, emoji_rate
                    count per character of the stripped body
- ratio_he/ar/en    share of all letters that are Hebrew / Arabic / Latin script
- upper_ratio       uppercase share of Latin letters
- has_greeting      1.0 if the first non-empty line opens with a greeting (he/en/ar)
- has_signoff       1.0 if one of the last 3 non-empty lines is a short sign-off,
                    or the last line ends in a dash signature such as "-d"
- send_hour         local hour of sent_at as a float (23:45 -> 23.75). sent_at
                    carries the operator's local offset (CONTRACT §4); a naive
                    datetime is taken as already local.

Bodies longer than _CAP characters are measured on their first _CAP characters (plus
the tail for the sign-off), and word_count is scaled up, to keep this under 5 ms.
"""

import re
from datetime import datetime

FEATURE_KEYS: tuple[str, ...] = (
    "char_len", "word_count", "avg_sentence_len", "newline_rate",
    "ratio_he", "ratio_ar", "ratio_en",
    "punct_rate", "exclaim_rate", "question_rate", "emoji_rate", "upper_ratio",
    "has_greeting", "has_signoff", "send_hour",
)

_CAP = 8000
_TAIL = 1000

# Niqqud / cantillation, harakat and other Arabic marks, tatweel: dropped before measuring.
_MARKS = (
    "[\u0591-\u05BD\u05BF\u05C1\u05C2\u05C4\u05C5\u05C7"
    "\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06DC\u06DF-\u06E4\u06E7\u06E8\u06EA-\u06ED"
    "\u0640\u200B-\u200F\u202A-\u202E\u2060\u2066-\u2069\uFE0E\uFE0F\uFEFF]"
)
_MARKS_RE = re.compile(_MARKS)

_WORD_RE = re.compile(r"[^\W_]+")
_LETTER_RE = re.compile(r"[^\W\d_]")
_HE_RE = re.compile("[\u05D0-\u05EA\u05EF-\u05F2\uFB1D-\uFB4F]")
_AR_RE = re.compile(
    "[\u0620-\u064A\u066E-\u06D3\u06D5\u06EE-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]"
)
_LATIN_RE = re.compile("[A-Za-z\u00C0-\u00D6\u00D8-\u00F6\u00F8-\u024F]")
_UPPER_RE = re.compile("[A-Z\u00C0-\u00D6\u00D8-\u00DE]")
_SENT_SPLIT_RE = re.compile(r"[.!?\u061F\n]+")
_PUNCT_RE = re.compile(
    "[!-/:-@\\[-`{-~\u00A1-\u00BF\u05BE\u05C0\u05C3\u05C6\u05F3\u05F4"
    "\u060C\u061B\u061F\u066A-\u066D\u06D4\u2010-\u2027\u2030-\u205E\u3001\u3002]"
)
# Emoji code points; skin-tone modifiers, ZWJ and variation selectors are not counted.
_EMOJI_RE = re.compile(
    "[\U0001F000-\U0001F3FA\U0001F400-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF"
    "\u2190-\u21FF\u2300-\u23FF\u3030\u303D\u3297\u3299\u00A9\u00AE\u203C\u2049\u2122\u2139]"
)

_GREETINGS = (
    # Hebrew
    "שלום רב", "שלום", "היי", "הי", "אהלן", "בוקר טוב", "צהריים טובים", "ערב טוב", "לכבוד", "שלום לכולם",
    # English
    "hi", "hello", "hey", "dear", "good morning", "good afternoon", "good evening", "greetings", "hiya",
    # Arabic (harakat already stripped)
    "السلام عليكم", "سلام", "مرحبا", "مرحبًا", "أهلا", "اهلا",
    "صباح الخير", "مساء الخير", "عزيزي", "عزيزتي", "تحية طيبة",
)
# Closing phrases that may be followed by a name on the same line ("בברכה, נועה").
_SIGNOFFS_STRONG = (
    # Hebrew
    "בברכה", "בברכת", "בהוקרה", "בתודה מראש", "להתראות",
    # English
    "best regards", "kind regards", "warm regards", "regards", "all the best", "sincerely", "cheers",
    "yours sincerely", "yours truly",
    # Arabic
    "مع خالص التحية", "مع التحية", "مع تحياتي", "تحياتي", "مع الشكر", "مع السلامة", "دمتم بخير",
)
# Everyday words that also open ordinary sentences ("Best time is now.", "Thanks, got it."):
# a sign-off only when the line is the phrase alone, optionally ending in punctuation.
_SIGNOFFS_WEAK = (
    "תודה", "תודה רבה", "בתודה", "שלך", "שלכם", "ביי", "יום טוב", "המשך יום טוב",
    "best", "yours", "thanks", "thank you", "many thanks", "br", "talk soon", "thx",
    "شكرا", "وشكرا", "شكرا جزيلا",
)


def _phrase_re(phrases: tuple[str, ...]) -> re.Pattern[str]:
    alts = "|".join(re.escape(p) for p in sorted(phrases, key=len, reverse=True))
    return re.compile(rf"^(?:{alts})(?![^\W\d_])")


_GREETING_RE = _phrase_re(_GREETINGS)
_SIGNOFF_STRONG_RE = _phrase_re(_SIGNOFFS_STRONG)
_SIGNOFF_WEAK_RE = _phrase_re(_SIGNOFFS_WEAK)
# A dash signature such as "-d" or "~Dan": no space after the dash, at the end of the
# last line ("10 - noon" and a "- Milk" bullet are not signatures).
_DASH_SIG_RE = re.compile(r"(?:^|\s)[-\u2013\u2014~][^\W\d_]{1,20}\.?\s*$")
# A whole last line that is a dash plus 1-2 name words: "- Dan", "-d", "~ Maya Cohen".
_DASH_LINE_RE = re.compile(r"^[-\u2013\u2014~]\s?[^\W\d_]{1,20}(?:\s[^\W\d_]{1,20})?\.?$")
_BULLET_RE = re.compile(r"^\s*(?:[-\u2013\u2014~*\u2022]|\d+[.)])")
_SENT_END_RE = re.compile(r"[.!?\u061F:;]")
_NAME_MAX_WORDS = 4
# Signature block lines after the closing: name, title, company, email, phone.
_ABBREV_RE = re.compile(
    r"(?<![^\W\d_])(?:dr|mr|mrs|ms|prof|eng|adv|ltd|inc|co|corp|jr|sr|st|ph\.d|m\.d|b\.sc|m\.sc)\.", re.IGNORECASE
)
_EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
# A phone line: a phone label, or at least 9 digits ("Total: 1500.00" and "10.30 - 12.00" aren't).
_PHONE_RE = re.compile(
    r"^(?:(tel|phone|mobile|cell|fax|טל|טלפון|נייד|פקס|هاتف|جوال|موبايل)\.?\s*[:.]?\s*)?[+(]?\d[\d\s().-]{5,}$",
    re.IGNORECASE,
)
_PHONE_MIN_DIGITS = 9
_SIG_LINES_STRONG = 5  # after a formal closing: name, title, company, email, phone
_SIG_LINES_WEAK = 2  # after an everyday closing ("תודה", "thanks"): name, phone/email
_TRAILING_PUNCT = ",\u060C.!"


def _norm_line(line: str) -> str:
    return line.strip().casefold()


def _is_name_like(rest: str) -> bool:
    """A signature name/title line: at most 4 words, no sentence punctuation
    (title/company abbreviations such as "Dr." or "Ltd." are allowed)."""
    rest = _ABBREV_RE.sub(" ", rest)
    return len(_WORD_RE.findall(rest)) <= _NAME_MAX_WORDS and not _SENT_END_RE.search(rest)


def _is_phone(s: str) -> bool:
    m = _PHONE_RE.match(s)
    return bool(m) and (m.group(1) is not None or sum(ch.isdigit() for ch in s) >= _PHONE_MIN_DIGITS)


def _is_sig_line(line: str) -> bool:
    s = line.strip()
    return _is_name_like(s) or bool(_EMAIL_RE.match(s)) or _is_phone(s)


def _signoff_kind(line: str, last: bool) -> str | None:
    """'strong' for a formal closing, 'weak' for an everyday one, else None."""
    n = _norm_line(line)
    m = _SIGNOFF_WEAK_RE.match(n)
    if m:
        rest = n[m.end():]
        if not _WORD_RE.search(rest):
            return "weak"  # the phrase alone: "Thanks,", "תודה", "best!"
        if last and rest.lstrip()[:1] in (",", "\u060C") and _is_name_like(rest.lstrip()[1:]):
            return "weak"  # "Thanks, Dan" / "תודה, נועה" as the very last line
    m = _SIGNOFF_STRONG_RE.match(n)
    # "Best regards,", "Cheers!", "Regards.", "בברכה, נועה"
    if m and _is_name_like(n[m.end():].strip().strip(_TRAILING_PUNCT)):
        return "strong"
    return None


def _nl(s: str) -> str:
    return s.replace("\r\n", "\n").replace("\r", "\n")


def _send_hour(sent_at: datetime) -> float:
    return sent_at.hour + sent_at.minute / 60 + sent_at.second / 3600


def _stripped_bounds(text: str) -> tuple[int, int]:
    """(start, end) of text.strip() without copying a huge body."""
    if len(text) <= 4 * _CAP:
        start = len(text) - len(text.lstrip())
        return start, max(start, len(text.rstrip()))
    head = text[:_CAP]
    start = len(head) - len(head.lstrip())
    if start == len(head):  # very long leading whitespace: rare, fall back (still linear)
        start = len(text) - len(text.lstrip())
    tail = text[-_CAP:]
    end = len(text) - (len(tail) - len(tail.rstrip()))
    if end == len(text) - len(tail):
        end = len(text.rstrip())
    return start, max(start, end)


def compute_style(text: str, sent_at: datetime) -> dict[str, float]:
    """Pure, deterministic, no I/O, < 5 ms. text = mail.body_text. Returns exactly FEATURE_KEYS."""
    out = dict.fromkeys(FEATURE_KEYS, 0.0)
    out["send_hour"] = float(_send_hour(sent_at))

    text = text or ""
    start, end = _stripped_bounds(text)
    total_len = end - start
    if total_len <= 0:
        return out

    # Line endings are normalized first, so CRLF and LF bodies give the same features:
    # the length, the cap decision and the cut are all on the normalized text.
    total_len -= text.count("\r\n", start, end)
    whole = total_len <= _CAP
    raw = _nl(text[start:end]) if whole else _nl(text[start:start + 2 * _CAP])[:_CAP]
    n = len(raw)  # rates are per character of the body as written (marks included)
    sample = _MARKS_RE.sub("", raw)
    tail = sample if whole else _MARKS_RE.sub("", _nl(text[max(start, end - 2 * _TAIL):end])[-_TAIL:])

    lines = [ln for ln in sample.split("\n") if ln.strip()]
    tail_lines = [ln for ln in tail.split("\n") if ln.strip()]

    has_greeting = bool(lines) and bool(_GREETING_RE.match(_norm_line(lines[0])))

    # Sign-off: scanning back over the last lines, a closing line followed only by
    # signature lines ("Best regards," / "Dr. Maya Cohen" / "Ops Manager" / an email
    # or phone), or a dash signature at the end.
    # A closing needs some body before it, and only a few signature lines after it.
    signoff_at = None  # index into tail_lines where the sign-off block starts
    last_i = len(tail_lines) - 1
    for i in range(last_i, max(-1, last_i - 1 - _SIG_LINES_STRONG), -1):
        kind = _signoff_kind(tail_lines[i], last=i == last_i)
        if kind:
            limit = _SIG_LINES_WEAK if kind == "weak" else _SIG_LINES_STRONG
            if last_i - i <= limit and i >= 1:
                signoff_at = i
            break
        if not _is_sig_line(tail_lines[i]):
            break
    dash_line = False  # the whole last line is the dash signature
    dash_sig = False
    if tail_lines:
        last = tail_lines[-1].strip()
        if _DASH_LINE_RE.match(last):
            prev = tail_lines[-2].strip() if len(tail_lines) > 1 else ""
            # "- Milk" under a bullet or under a "Shopping list:" header is a list item
            dash_line = dash_sig = not (_BULLET_RE.match(prev) or prev.endswith((":", "\u061B")))
        else:
            dash_sig = bool(_DASH_SIG_RE.search(last))  # "... folder. -d"
    has_signoff = signoff_at is not None or dash_sig

    # Text for sentence statistics: without greeting line and sign-off block.
    sent_lines = lines
    if whole:
        if signoff_at is not None:
            sent_lines = sent_lines[:signoff_at]
        elif dash_line:
            sent_lines = sent_lines[:-1]
        elif dash_sig:
            sent_lines = [*sent_lines[:-1], _DASH_SIG_RE.sub("", sent_lines[-1])]
    if has_greeting and len(sent_lines) > 1:
        sent_lines = sent_lines[1:]
    sentence_words = [len(_WORD_RE.findall(s)) for s in _SENT_SPLIT_RE.split("\n".join(sent_lines))]
    sentence_words = [w for w in sentence_words if w]
    if sentence_words:
        out["avg_sentence_len"] = sum(sentence_words) / len(sentence_words)

    words = len(_WORD_RE.findall(sample))
    out["char_len"] = float(total_len)
    out["word_count"] = float(words if whole else round(words * total_len / n))

    # Script shares are taken over letters only, so digits, signs and marks of a
    # script's block can't push a share above 1.
    letter_str = "".join(_LETTER_RE.findall(sample))
    letters = len(letter_str)
    latin = _LATIN_RE.findall(letter_str)
    if letters:
        out["ratio_he"] = len(_HE_RE.findall(letter_str)) / letters
        out["ratio_ar"] = len(_AR_RE.findall(letter_str)) / letters
        out["ratio_en"] = len(latin) / letters
    if latin:
        out["upper_ratio"] = len(_UPPER_RE.findall("".join(latin))) / len(latin)

    out["newline_rate"] = sample.count("\n") / n
    out["punct_rate"] = len(_PUNCT_RE.findall(sample)) / n
    out["exclaim_rate"] = sample.count("!") / n
    out["question_rate"] = (sample.count("?") + sample.count("\u061F")) / n
    out["emoji_rate"] = len(_EMOJI_RE.findall(sample)) / n
    out["has_greeting"] = 1.0 if has_greeting else 0.0
    out["has_signoff"] = 1.0 if has_signoff else 0.0
    return {k: float(v) for k, v in out.items()}
