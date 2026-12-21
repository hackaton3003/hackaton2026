"""HTML to plain text for mail bodies and HTML attachments (mail-forensics, mail-injection-guard skills).

Drops scripts, styles, head/title and hidden elements: display:none, visibility:hidden, the hidden attribute,
zero font-size/opacity/height/width, off-screen positioning, white text not on a dark background, and classes or
ids that a <style> block hides. Keeps line breaks at block elements. Never fetches anything.

Hostile-input bounds: input capped at MAX_HTML chars, every tag/text step O(1) amortized (suppression and
dark-background are counters; implied-close searches look at most SEARCH deep, and an end tag deeper than that
is found through a per-tag open count, the scan paid for by the elements it pops). The open-element stack
has no cap below what MAX_HTML chars can open (a tag takes at least 3 chars), so every element is classified and
matched to its end tag: no depth trick shows hidden text or hides visible text (PR #12 item 5, D75).
"""

from __future__ import annotations

import re
from html.parser import HTMLParser

MAX_HTML = 1_000_000
MAX_STACK = MAX_HTML // 3 + 1  # more than any input can open: never reached (D75)
MAX_HIDDEN = 20_000  # hidden text kept for the INJ-1 scan
SEARCH = 64

_SKIP = {"script", "style", "head", "title", "template", "noscript", "object", "embed", "iframe", "svg", "math"}
_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
_BLOCK = {
    "p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "table", "ul", "ol", "blockquote",
    "pre", "hr", "section", "article", "header", "footer", "dd", "dt",
}
# No two quantifiers may compete for the same characters, or a long run of zeros or spaces backtracks
# quadratically (code review of D119: 1 MB of "opacity:000..." took 170 s). Same language as before.
_ZERO = r"-?(?:0+(?:\.0+)?|\.0+)(?:px|pt|em|rem|%|vh|vw)?\s*(?:!important\s*)?(?:;|$)"
_HIDDEN_STYLE = re.compile(
    r"display\s*:\s*none|visibility\s*:\s*(?:hidden|collapse)"
    rf"|font-size\s*:\s*{_ZERO}|opacity\s*:\s*{_ZERO}|(?:max-)?(?:height|width)\s*:\s*{_ZERO}"
    r"|(?:left|top|right|text-indent|margin-left|margin-top)\s*:\s*-\s*\d{3,}"
    r"|clip\s*:\s*rect\(\s*0",
    re.I,
)
_WHITE = (
    r"(?:white|#f{3}\b|#f{6}\b|#fefefe|transparent"
    r"|rgba?\(\s*25[0-5]\s*,\s*25[0-5]\s*,\s*25[0-5]\s*(?:,\s*[\d.]+\s*)?\))"
)
_WHITE_COLOR = re.compile(rf"(?:^|;)\s*color\s*:\s*{_WHITE}", re.I)
_BG = re.compile(r"background(?:-color)?\s*:\s*([^;]+)", re.I)
_WHITE_ONLY = re.compile(rf"^\s*{_WHITE}\s*(?:!important\s*)?$", re.I)
_STYLE_TAG = re.compile(r"<style", re.I)
_RAW_SLASH = {"script", "style"}  # `<x/>` that both passes treat as a start tag with raw text after it
# CSS strings are kept whole (a `/*` inside one is no comment); comments (an unclosed one runs to the block's
# end) and CDO/CDC become a space. Every alternative always matches once started, so the scan is linear.
_CSS_TOKEN = re.compile(r""""(?:[^"\\\n]|\\.)*"?|'(?:[^'\\\n]|\\.)*'?|/\*.*?(?:\*/|\Z)|<!--|-->""", re.S)
_BRACES = re.compile(r"([{}])")
MAX_SELECTOR = 500
MAX_RULE_BODY = 2000
_SIMPLE_SEL = re.compile(r"^[a-z0-9]*([.#])([\w-]+)$", re.I)

# HTML5 implied end tags: a start tag closes these open elements (as a browser would), so an unclosed hidden
# <p>/<li>/<td> can't hide the visible text after it.
_P_CLOSERS = {
    "p", "div", "ul", "ol", "dl", "table", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre", "section",
    "article", "header", "footer", "hr", "li", "dt", "dd", "form", "nav", "aside", "address", "fieldset", "figure",
    "main", "menu", "details", "center",
}
_CLOSES: dict[str, set[str]] = {t: {"p"} for t in _P_CLOSERS}
_CLOSES.update({
    "li": {"p", "li"}, "dt": {"p", "dt", "dd"}, "dd": {"p", "dt", "dd"},
    "td": {"td", "th"}, "th": {"td", "th"}, "tr": {"tr", "td", "th"},
    "tbody": {"tr", "td", "th", "thead", "tbody", "tfoot"}, "thead": {"tr", "td", "th", "tbody", "tfoot"},
    "tfoot": {"tr", "td", "th", "thead", "tbody"}, "option": {"option"}, "optgroup": {"option", "optgroup"},
})
_SCOPE = {"table", "ul", "ol", "dl", "select", "html", "body", "td", "th"}  # implied closing stops here


class _StyleText(HTMLParser):
    """First pass: the text of every <style> element, as the tokenizer _Text uses splits it, so a block starts and
    ends where the parser (and a browser) says, not where a regex guesses (comments, attribute values, `</style/>`).
    No block or size cap below MAX_HTML: a hiding rule after many empty blocks still counts (D119, D120).
    `<style/>` opens a block too (a browser ignores the slash on a non-void element), and each block's CSS
    comments and `<!--`/`-->` are dropped before its rules are read (D122)."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.css: list[str] = []
        self.block: list[str] | None = None  # the open <style> element's text

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() == "style" and self.block is None:
            self.block = []

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in _RAW_SLASH:  # as _Text does: <script/> text is never CSS
            self.handle_starttag(tag, attrs)
            self.set_cdata_mode(tag.lower())

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "style":
            self.end_block()

    def handle_data(self, data: str) -> None:
        if self.block is not None:
            self.block.append(data)

    def end_block(self) -> None:
        """A block ends at </style> or at the end of the mail. Its trailing `}` closes an unfinished rule, as a
        browser closes open blocks at the end of a stylesheet, and stops a rule spanning two blocks."""
        if self.block is not None:
            self.css.append(_strip_css_comments("".join(self.block)) + "}")
            self.block = None


def _strip_css_comments(css: str) -> str:
    """Drop /* ... */ comments and the CDO/CDC tokens, keeping CSS strings as they are (D123). Linear."""
    return _CSS_TOKEN.sub(lambda m: m.group() if m.group()[0] in "\"'" else " ", css)


def _style_text(html: str) -> str:
    if not _STYLE_TAG.search(html):
        return ""  # most mails: skip the second parse
    p = _StyleText()
    try:
        p.feed(html)
        p.close()
    except Exception:  # noqa: BLE001,S110 - hostile HTML: keep what was parsed so far
        pass
    p.end_block()  # a <style> still open at the end of the mail
    return "".join(p.css)


def _rules(block: str):
    """(selectors, body) of every innermost `selectors { body }` in style text, as the old regex
    ([^{}]{1,500})\\{([^{}]{0,2000})\\} found them (the last MAX_SELECTOR chars before '{', a body of at most
    MAX_RULE_BODY chars), from one linear split at the braces instead of a 500-char try at every position (D119)."""
    parts = _BRACES.split(block)  # text, brace, text, brace, ...: the texts hold no braces
    for i in range(0, len(parts) - 3, 2):
        if parts[i + 1] == "{" and parts[i + 3] == "}" and parts[i] and len(parts[i + 2]) <= MAX_RULE_BODY:
            yield parts[i][-MAX_SELECTOR:], parts[i + 2]


def _hidden_selectors(html: str) -> tuple[set[str], set[str]]:
    """Classes and ids that a <style> block hides (simple .x / #x / tag.x selectors only). Linear time."""
    classes: set[str] = set()
    ids: set[str] = set()
    for selectors, body in _rules(_style_text(html[:MAX_HTML])):
        if not _HIDDEN_STYLE.search(body) and not _WHITE_COLOR.search(body):
            continue
        for sel in selectors.split(","):
            m = _SIMPLE_SEL.match(sel.strip())
            if m:
                (classes if m.group(1) == "." else ids).add(m.group(2).lower())
    return classes, ids


class _Text(HTMLParser):
    def __init__(self, hidden_classes: set[str], hidden_ids: set[str]) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.stack: list[tuple[str, bool, bool, bool]] = []  # (tag, suppresses text, dark background, _SKIP tag)
        self.n_suppress = 0
        self.n_dark = 0
        self.n_skip = 0  # open script/style/head/... elements: not "hidden text" for INJ-1
        self.open_count: dict[str, int] = {}  # open elements per tag: an end tag deeper than SEARCH still matches
        self.hidden: list[str] = []  # text a reader can't see (hidden by style/attribute), capped at MAX_HIDDEN
        self.n_hidden = 0
        self.hidden_classes = hidden_classes
        self.hidden_ids = hidden_ids

    def _pop_to(self, i: int) -> None:
        for t, s, d, k in self.stack[i:]:
            self.open_count[t] -= 1
            self.n_suppress -= s
            self.n_dark -= d
            self.n_skip -= k
        del self.stack[i:]

    def _find(self, tags: set[str], scope: set[str] = frozenset()) -> int | None:
        for i in range(len(self.stack) - 1, max(-1, len(self.stack) - 1 - SEARCH), -1):
            t = self.stack[i][0]
            if t in tags:
                return i
            if t in scope:
                return None
        return None

    def _classify(self, tag: str, attrs: list[tuple[str, str | None]]) -> tuple[bool, bool]:
        hidden, dark, white = tag in _SKIP, False, False
        for name, value in attrs:
            name, value = name.lower(), (value or "")
            if name == "hidden" or (name == "aria-hidden" and value.strip().lower() == "true"):
                hidden = True
            elif name == "class" and self.hidden_classes:
                hidden |= any(c.lower() in self.hidden_classes for c in value.split()[:20])
            elif name == "id" and value.strip().lower() in self.hidden_ids:
                hidden = True
            elif name == "style" and value:
                v = value[:4000]
                if _HIDDEN_STYLE.search(v):
                    hidden = True
                white |= bool(_WHITE_COLOR.search(v))
                bg = _BG.search(v)
                if bg and not _WHITE_ONLY.match(bg.group(1)):
                    dark = True
            elif name == "color" and tag == "font" and re.fullmatch(_WHITE, value[:200].strip(), re.I):
                white = True
            elif name == "bgcolor" and value.strip() and not _WHITE_ONLY.match(value[:200]):
                dark = True
        if white and not dark and self.n_dark == 0:
            hidden = True  # white (or transparent) text on the default white background
        return hidden, dark

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        closes = _CLOSES.get(tag)
        if closes:
            i = self._find(closes, _SCOPE)
            if i is not None:
                self._pop_to(i)
        if tag in _BLOCK and not self.n_suppress:
            self.out.append("\n")
        if tag in _VOID or len(self.stack) >= MAX_STACK:
            return
        hidden, dark = self._classify(tag, attrs)
        skip = tag in _SKIP
        self.stack.append((tag, hidden, dark, skip))
        self.open_count[tag] = self.open_count.get(tag, 0) + 1
        self.n_suppress += hidden
        self.n_dark += dark
        self.n_skip += skip

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag in _RAW_SLASH:
            # `<style/>`/`<script/>`: a browser ignores the slash and reads raw text up to the end tag; both passes
            # (_StyleText too) do the same, so they split the mail alike. Other `<x/>` stay no-ops here: honouring
            # the slash on svg/math (foreign content) and implying </head> need more than this (D123).
            self.handle_starttag(tag, attrs)
            self.set_cdata_mode(tag)
            return
        if tag in _BLOCK and not self.n_suppress:
            self.out.append("\n")

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        i = self._find({tag})
        if i is None and self.open_count.get(tag):
            # open deeper than SEARCH (e.g. under 70 unclosed <span>s), as a browser closes it: scan down to it.
            # Everything above it is popped, so the scan is paid for by the elements it removes (linear overall).
            i = next(j for j in range(len(self.stack) - 1, -1, -1) if self.stack[j][0] == tag)
        if i is not None:
            self._pop_to(i)
        if tag in _BLOCK and not self.n_suppress:
            self.out.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.n_suppress:
            self.out.append(data)
        elif not self.n_skip and self.n_hidden < MAX_HIDDEN:
            self.hidden.append(data[: MAX_HIDDEN - self.n_hidden])
            self.n_hidden += len(self.hidden[-1])


def _parse(html: str) -> _Text:
    html = html[:MAX_HTML]
    p = _Text(*_hidden_selectors(html))
    try:
        p.feed(html)
        p.close()
    except Exception:  # noqa: BLE001,S110 - hostile HTML: keep what was parsed so far
        pass
    return p


def hidden_text(html: str) -> str:
    """The text html_to_text() drops because it is hidden from the reader (style, hidden attribute, white text,
    hiding classes), not script/style/head content; space-joined, at most MAX_HIDDEN chars (INJ-1 `hidden`)."""
    return " ".join(" ".join(_parse(html).hidden).split())


def html_texts(html: str) -> tuple[str, str]:
    """(html_to_text(html), hidden_text(html)) from one parse."""
    p = _parse(html)
    return _visible(p), " ".join(" ".join(p.hidden).split())


def html_to_text(html: str) -> str:
    return _visible(_parse(html))


def _visible(p: _Text) -> str:
    text = "".join(p.out).replace("\r\n", "\n").replace("\r", "\n").replace("\xa0", " ")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n")]
    text = "\n".join(lines)
    return re.sub(r"\n{3,}", "\n\n", text).strip()
