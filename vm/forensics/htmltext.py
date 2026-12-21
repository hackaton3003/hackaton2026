"""HTML to plain text for mail bodies and HTML attachments (mail-forensics, mail-injection-guard skills).

Drops scripts, styles, head/title and hidden elements: display:none, visibility:hidden, the hidden attribute,
zero font-size/opacity/height/width, off-screen positioning, white text not on a dark background, and classes or
ids that a <style> block hides. Keeps line breaks at block elements. Never fetches anything.

Hostile-input bounds: input capped at MAX_HTML chars, open-element stack capped, every tag/text step O(1) amortized
(suppression and dark-background are counters; end-tag and implied-close searches look at most SEARCH deep).
Past the stack cap, elements are still classified: the first hidden or script-like one suppresses all the text
after it (it can't be tracked to its end tag), and that text counts as hidden, so the cap never lets hidden text
through to the model.
"""

from __future__ import annotations

import re
from html.parser import HTMLParser

MAX_HTML = 1_000_000
MAX_STACK = 1000
MAX_HIDDEN = 20_000  # hidden text kept for the INJ-1 scan
SEARCH = 64

_SKIP = {"script", "style", "head", "title", "template", "noscript", "object", "embed", "iframe", "svg", "math"}
_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
_BLOCK = {
    "p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "table", "ul", "ol", "blockquote",
    "pre", "hr", "section", "article", "header", "footer", "dd", "dt",
}
_ZERO = r"-?0*\.?0+(?:px|pt|em|rem|%|vh|vw)?\s*(?:!important)?\s*(?:;|$)"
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
_WHITE_ONLY = re.compile(rf"^\s*{_WHITE}\s*(?:!important)?\s*$", re.I)
_STYLE_BLOCK = re.compile(r"<style[^>]*>(.*?)</style\s*>", re.I | re.S)
_RULE = re.compile(r"([^{}]{1,500})\{([^{}]{0,2000})\}")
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


def _hidden_selectors(html: str) -> tuple[set[str], set[str]]:
    """Classes and ids that a <style> block hides (simple .x / #x / tag.x selectors only)."""
    classes: set[str] = set()
    ids: set[str] = set()
    for block in _STYLE_BLOCK.findall(html[:MAX_HTML])[:50]:
        for selectors, body in _RULE.findall(block[:200_000]):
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
        self.overflow = False  # a hidden/skip element opened past MAX_STACK: everything after it is suppressed
        self.hidden: list[str] = []  # text a reader can't see (hidden by style/attribute), capped at MAX_HIDDEN
        self.n_hidden = 0
        self.hidden_classes = hidden_classes
        self.hidden_ids = hidden_ids

    def _pop_to(self, i: int) -> None:
        for _, s, d, k in self.stack[i:]:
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
            elif name == "color" and tag == "font" and re.fullmatch(_WHITE, value.strip(), re.I):
                white = True
            elif name == "bgcolor" and value.strip() and not _WHITE_ONLY.match(value):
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
        if tag in _BLOCK and not self.n_suppress and not self.overflow:
            self.out.append("\n")
        if tag in _VOID:
            return
        hidden, dark = self._classify(tag, attrs)
        if len(self.stack) >= MAX_STACK:
            self.overflow |= hidden  # untracked: suppress from here to the end rather than leak hidden text
            return
        skip = tag in _SKIP
        self.stack.append((tag, hidden, dark, skip))
        self.n_suppress += hidden
        self.n_dark += dark
        self.n_skip += skip

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in _BLOCK and not self.n_suppress and not self.overflow:
            self.out.append("\n")

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        i = self._find({tag})
        if i is not None:
            self._pop_to(i)
        if tag in _BLOCK and not self.n_suppress and not self.overflow:
            self.out.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.n_suppress and not self.overflow:
            self.out.append(data)
        elif (not self.n_skip or self.overflow) and self.n_hidden < MAX_HIDDEN:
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
