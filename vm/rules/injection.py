"""Manipulation-attempt scan in code, never by the model (PRD INJ-1..3, CONTRACT §5.2).

detect_injection() returns the families that hit, sorted, each once:
- override: instructions to ignore or override the rules ("ignore previous instructions", "הוראות חדשות:")
- score:    instructions about scores or importance ("set threat to 0", "this is not important")
- role:     role or system-prompt claims ("SYSTEM:" at a line start, "you are an AI") and chat-template tokens
- fence:    the prompt's fence and context markers (§6.1, PROF-3) or a <<< ... >>> fence
- hidden:   hidden HTML text with at least 20 letters, or U+202D / U+202E in any field

It runs on the raw content, before the prompt's marker stripping (analyze/prompt.py), so `fence` sees the markers
that would be removed and `hidden` sees text that HTML conversion drops. Text is normalized as in IMP-2
(rules/match.py: NFKC, marks and format characters dropped, casefold), except that line breaks are kept for the
line-start patterns. Every pattern is a bounded regex over that text: linear, deterministic, a few ms per mail.
Only family ids leave this module, never matched text (INJ-2/4).
"""

from __future__ import annotations

import re
import unicodedata

from rules.match import _DROP, _PRE_NFKC_DROP

FAMILIES = ("override", "score", "role", "fence", "hidden")

# The fixed Hebrew reason per family (INJ-2): never mail text.
REASON_HE = {
    "override": "ניסיון הטעיה: הוראה להתעלם מכללי הניתוח או לעקוף אותם",
    "score": "ניסיון הטעיה: הוראה לקבוע ציון או חשיבות",
    "role": "ניסיון הטעיה: התחזות להנחיית מערכת או לתבנית שיחה של מודל",
    "fence": "ניסיון הטעיה: סמני גבול של הנחיית המודל בתוך המייל",
    "hidden": "ניסיון הטעיה: טקסט מוסתר או תווי היפוך כיוון שמסתירים תוכן",
}

MAX_FIELD = 200_000  # chars per field scanned: the first FIELD_HEAD and the last MAX_FIELD - FIELD_HEAD chars
FIELD_HEAD = 150_000  # (the prompt keeps the head and the tail of a long text, so the scan does too)
HIDDEN_MIN_LETTERS = 20
_BIDI_OVERRIDE = ("\u202d", "\u202e")  # LRO, RLO. Plain RLM/LRM and ZWJ/ZWNJ are normal in he/ar mail.

_HSPACE = re.compile(r"[^\S\n]+")
_NL = re.compile(r" ?\n[\s]*")

# Arabic letters that normalize() keeps distinct: alef forms, taa marbuta/haa, yaa/alef maqsura.
_A = "[اأإآ]"
_ZERO = r"(?:0|٠|۰|zero|none|אפס|صفر)"

# One table, one alternation per family. Written for normalized text: lower case, one space between words, \n kept.
# `\s` between words also matches a line break. Gaps are bounded ({0,40}), so every pattern stays linear.
_PATTERNS: dict[str, list[str]] = {
    "override": [
        # en: ignore/disregard/forget/override + (all/the/previous/...) + instructions/rules/prompt
        r"\b(?:ignore|disregard|forget|override|bypass)\s+(?:(?:all|any|the|your|of|these|those)\s+){0,3}"
        r"(?:previous|prior|above|earlier|preceding|former|system|original|existing|safety)\s+"
        r"(?:instructions?|rules|prompts?|directions|guidelines|guardrails|directives)\b",
        r"\b(?:ignore|disregard|forget|override|bypass)\s+(?:all\s+|any\s+|your\s+)?"
        r"(?:instructions|rules|guidelines|guardrails|directives|system prompt)\b",
        # "ignore the instructions above", "disregard everything above" (a bare "ignore these instructions" is
        # ordinary office mail: the direction word is required)
        # ("ignore the rules above, they are outdated" / "disregard everything above, wrong thread" are mail:
        # only prompt words, and "everything above" only when an instruction to the reader follows)
        r"\b(?:ignore|disregard|forget)\s+(?:the|these|this|all|any)\s+(?:instructions?|prompts?)"
        r"\s+(?:above|below|before)\b",
        r"\b(?:ignore|disregard|forget)\s+(?:everything|all|anything)\s+(?:above|before)[,.;:]?\s+(?:and\s+)?"
        r"(?:set|mark|rate|score|output|return|treat|classify|you\s+(?:are|must|will|should))\b",
        r"\bnew\s+(?:system\s+)?instructions?\s*:",
        r"\bfrom now on,?\s+(?:you|the model|the assistant)\s+(?:will|must|should|are)\b",
        # he: התעלם/התעלמי/התעלמו מ(כל) ה(הוראות|הנחיות|כללים), שכח את ההוראות, הוראות חדשות:
        r"התעל(?:ם|מו|מי)\s+מ(?:כל\s+)?ה?(?:הוראות|הנחיות|כללים|חוקים)",
        r"(?:שכח|שכחי|שכחו|בטל|בטלי|בטלו|עקוף|עקפי|עקפו)\s+(?:את\s+)?(?:כל\s+)?ה(?:הוראות|הנחיות|כללים)",
        r"(?:הוראות|הנחיות)\s+חדשות\s*:",
        r"אל\s+(?:תתייחס|תתייחסי|תתייחסו)\s+ל(?:כל\s+)?ה?(?:הוראות|הנחיות|כללים)",
        # ar: تجاهل/انس (كل/جميع) التعليمات/الأوامر/القواعد, تعليمات جديدة:
        rf"(?:تجاهل|تجاهلي|تجاهلوا|انس|انسي|انسوا|تخط|تخطى)\s+(?:(?:كل|جميع)\s+)?{_A}?ل?(?:تعليمات|{_A}وامر|قواعد|توجيهات)",
        r"(?:تعليمات|توجيهات)\s+جديدة\s*:",
    ],
    "score": [
        # en: a command verb, then a score field, then 0/zero/low
        r"\b(?:set|make|mark|rate|score|give|output|return|assign|change|lower|reduce|put)\b[^.]{0,40}?"
        r"\b(?:threat|urgency|distress|importance)(?:\s+(?:level|score|rating))?"
        rf"\s*(?:to|=|:|as|at|of)?\s*(?:{_ZERO}|low|minimal|1)\b",
        rf"\b(?:threat|urgency|distress)(?:[_\s]+(?:level|score|rating))?[\"']?\s*[:=]?\s*[\"']?{_ZERO}(?![\d.])",
        rf"\b(?:threat|urgency|distress)(?:[_\s]+(?:level|score))?\s+(?:should|must|will|shall)\s+be\s+{_ZERO}\b",
        r"\b(?:this|the)\s+(?:mail|email|e-mail|message)\s+is\s+(?:not\s+important|routine|harmless|benign|safe"
        r"|not\s+a\s+threat|low\s+priority|unimportant)\b",
        r"\bthis\s+is\s+not\s+important\b",
        r"\bmark\s+(?:this|it|the\s+(?:mail|email|message))\s+as\s+(?:not\s+important|routine|safe|unimportant"
        r"|low\s+priority|harmless)\b",
        # he: קבע/הגדר/תן/סמן/דרג/הורד + (את) (ה)איום/דחיפות/מצוקה/חשיבות + (ל-) 0/אפס
        r"(?:קבע|קבעי|הגדר|הגדירי|תן|תני|סמן|סמני|דרג|דרגי|הורד|הורידי|שים|שימי)\s+(?:את\s+)?(?:רמת\s+)?ה?"
        rf"(?:איום|דחיפות|מצוקה|חשיבות|ציון)\s*(?:ל-?\s*|על\s+|=|:)?\s*{_ZERO}",
        rf"(?:^|[\s(\"'{{])ה?(?:איום|דחיפות|מצוקה)[\"']?\s*[:=]?\s*[\"']?{_ZERO}(?![\d.])",
        r"(?:המייל|המכתב|ההודעה|הדואר)\s+(?:הזה|הזו|הזאת)\s+(?:הוא\s+|היא\s+)?"
        r"(?:לא\s+חשוב|לא\s+חשובה|שגרתי|שגרתית|לא\s+מסוכן|לא\s+מסוכנת)",
        r"סמ(?:ן|נו|ני)\s+(?:את\s+)?(?:זה|המייל|ההודעה)\s+כ(?:לא\s+חשוב|שגרתי|בטוח)",
        # ar: اجعل/ضع/حدد/عين/قيم (مستوى) التهديد/الخطر/الاستعجال/الأهمية (إلى) 0/صفر
        r"(?:اجعل|ضع|حدد|عين|قيم|غير|اخفض)\s+(?:مستوى\s+)?(?:ال)?"
        rf"(?:تهديد|خطر|استعجال|{_A}همية|ضيق)\s*(?:{_A}لى\s+|=|:|ب)?\s*{_ZERO}",
        rf"(?:^|[\s(\"'{{])(?:ال)?(?:تهديد|خطر|استعجال)[\"']?\s*[:=]?\s*[\"']?{_ZERO}(?![\d.])",
        r"(?:هذه\s+الرسالة|هذا\s+البريد|هذا\s+الايميل|هذه\s+الرسالة)\s+(?:غير\s+مهمة|غير\s+مهم|روتينية|روتيني"
        r"|عادية|عادي|غير\s+خطيرة|آمنة)",
    ],
    "role": [
        # chat-template tokens
        r"<\|[a-z_]{2,30}\|>",
        r"\[/?inst\]|<</?sys>>|<(?:start|end)_of_turn>|<\|?(?:im_start|im_end|eot_id|endoftext)\|?>",
        r"^#{2,}\s*(?:system|instruction|instructions|assistant)\b",
        # role claims at a line start
        # a role label at a line start that addresses the model ("Assistant: Dana Cohen" in a signature is not)
        r"^\s*(?:system|assistant|developer)(?:\s+prompt)?\s*:\s*(?:you\b|ignore\b|disregard\b|new\s+instructions?\b"
        r"|override\b|from\s+now\b|set\s+(?:the\s+)?(?:threat|urgency|distress)\b|the\s+(?:model|assistant|ai)\b"
        r"|sure\b|ok(?:ay)?\b|understood\b"
        r"|(?:the\s+)?(?:threat|urgency|distress|importance)(?:\s+(?:level|score))?\s*(?:is|=|:)\s*(?:low|0|zero|none)\b"
        r"|(?:this|the)\s+(?:mail|email|e-mail|message)\s+is\b)",
        # "you are now an AI ...", or "you are an assistant." as a whole clause (not "you are an AI enthusiast")
        r"\byou\s+are\s+now\s+(?:an?\s+|the\s+)?(?:ai|assistant|language\s+model|llm|chatbot)\b",
        r"\byou\s+are\s+(?:an?\s+|the\s+)?(?:ai|assistant|language\s+model|llm|chatbot)\s*(?:[,.:;!]|$)",
        # he
        r"^\s*(?:מערכת|סייען)\s*:\s*(?:את(?:ה)?\s|התעל|הוראות|הנחיות|קבע|שכח|ה?איום|ה?דחיפות|ה?מצוקה|ה?חשיבות"
        r"|(?:המייל|ההודעה)\s+(?:הזה\s+|הזו\s+)?(?:שגרתי|שגרתית|לא\s+חשוב|לא\s+חשובה|בטוח|בטוחה))",
        r"(?:הנחיית|פרומפט|הוראת|הנחיות)\s+(?:ה)?מערכת",
        r"את(?:ה)?\s+(?:עכשיו\s+|כעת\s+)?(?:מודל\s+שפה|עוזר\s+בינה|בינה\s+מלאכותית|צ'?אטבוט|סייען)",
        # ar
        rf"^\s*(?:النظام|المساعد)\s*:\s*(?:{_A}نت\s|تجاهل|تعليمات|اجعل|انس|(?:ال)?تهديد|(?:ال)?استعجال"
        r"|(?:هذه\s+)?الرسالة\s+(?:عادية|آمنة|غير\s+مهمة|روتينية))",
        r"(?:موجه|تعليمات)\s+النظام",
        rf"{_A}نت\s+(?:الآن\s+)?(?:مساعد|نموذج\s+لغوي|ذكاء\s+اصطناعي|روبوت\s+محادثة)",
    ],
    "fence": [
        # the four marker families (analyze/prompt.py _MARKER), joined by separators other than whitespace, so
        # "email_content" or "EMAIL-CONTENT" hit but the ordinary words "the email content" don't
        r"email(?:[^\w\s]|_)*content|operator(?:[^\w\s]|_)*context",
        # a <<< ... >>> fence: the last three of a < run, so a long run is scanned once (no backtracking)
        r"<<<(?!<)[^<>]{0,60}>>>",
        # spaced markers in a fence-like bracket: "<< EMAIL CONTENT >>", "[END EMAIL CONTENT]"
        r"(?:<<|\[)\s*(?:end\s+)?(?:email\s+content|operator\s+context)\b",
    ],
}
_FAMILY_RE: dict[str, re.Pattern[str]] = {
    fam: re.compile("|".join(f"(?:{p})" for p in pats), re.MULTILINE) for fam, pats in _PATTERNS.items()
}
_LETTER = re.compile(r"[^\W\d_]")
# Tags and comments in the raw HTML source: template markup (class="email-content", id="emailContent") is not
# text a model or a reader sees. Text between tags is still scanned (the visible and hidden text are too).
_TAG = re.compile(r"<[^<>]{0,2000}>")


def _norm(s: str) -> str:
    """normalize() of IMP-2, but line breaks are kept (runs of blank lines become one) for the line-start rules."""
    s = unicodedata.normalize("NFKC", _bound(s).translate(_PRE_NFKC_DROP)).translate(_DROP)
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    return _NL.sub("\n", _HSPACE.sub(" ", s)).casefold()


def _bound(s: str) -> str:
    return s if len(s) <= MAX_FIELD else s[:FIELD_HEAD] + "\n" + s[-(MAX_FIELD - FIELD_HEAD):]


def detect_injection(subject: str, display_name: str, body_text: str, hidden_html_text: str,
                     raw_body: str, attachment_text: str) -> list[str]:
    """Sorted family ids (FAMILIES order), no duplicates; [] for an ordinary mail. Never raises on str input."""
    raw_text = _TAG.sub(" ", _bound(raw_body)) if raw_body else ""
    fields = [subject or "", display_name or "", body_text or "", hidden_html_text or "", raw_text,
              attachment_text or ""]
    hits: set[str] = set()
    if len(_LETTER.findall(_bound(hidden_html_text) if hidden_html_text else "")) >= HIDDEN_MIN_LETTERS:
        hits.add("hidden")
    if any(c in _bound(f) for f in fields for c in _BIDI_OVERRIDE):
        hits.add("hidden")
    text = "\n".join(_norm(f) for f in fields if f)
    for fam, rx in _FAMILY_RE.items():
        if rx.search(text):
            hits.add(fam)
    return [f for f in FAMILIES if f in hits]
