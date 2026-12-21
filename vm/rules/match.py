"""Keyword and area matching in code, never by the model (PRD IMP-2/3, AREA-2; CONTRACT §5.2).

text = subject + "\\n" + body_text + "\\n" + attachment text.
Config comes from the app via /config (CONTRACT §3); a missing file means empty.
"""

from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path

CONFIG_DIR = Path("/config")

# Hebrew cantillation + niqqud (keeps maqaf U+05BE, paseq U+05C0, sof pasuq U+05C3),
# Arabic harakat + Quranic marks, tatweel U+0640 (local-llm-agent skill).
_MARKS = re.compile(
    r"[\u0591-\u05BD\u05BF\u05C1\u05C2\u05C4\u05C5\u05C7\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]"
)
_WS = re.compile(r"\s+")
_AREA_ID = re.compile(r"^a[0-9]+$")


def normalize(s: str) -> str:
    """NFKC + strip Hebrew niqqud/cantillation, Arabic harakat, tatweel + casefold.

    Also drops invisible format characters (Unicode Cf: zero-width, bidi controls, soft hyphen), so they
    can't hide a keyword, and collapses whitespace runs to one space, so a line wrap can't split an alias.
    """
    s = _MARKS.sub("", unicodedata.normalize("NFKC", s))
    s = "".join(c for c in s if unicodedata.category(c) != "Cf")
    return _WS.sub(" ", s).casefold()


def _needle(s: str) -> str:
    """Normalized pattern, or '' if nothing is left to match (blank or marks only)."""
    n = normalize(s)
    return n if n.strip() else ""


def match_keywords(text: str, keywords: list[str]) -> list[str]:
    """Keywords (as configured, config order, once each) that occur as a normalized substring of text."""
    hay = normalize(text)
    hits: list[str] = []
    for kw in keywords:
        n = _needle(kw)
        if n and n in hay and kw not in hits:
            hits.append(kw)
    return hits


def match_areas(text: str, areas: list[dict]) -> list[tuple[str, str]]:
    """[(area_id, alias)], at most one per area: the first matching alias in the area's alias order."""
    hay = normalize(text)
    hits: list[tuple[str, str]] = []
    seen: set[str] = set()
    for area in areas:
        area_id = area["id"]
        if area_id in seen:
            continue
        for alias in area.get("aliases", []):
            n = _needle(alias)
            if n and n in hay:
                hits.append((area_id, alias))
                seen.add(area_id)
                break
    return hits


def _read_json(path: Path) -> object:
    """Parsed JSON, or None if the file is missing. Invalid JSON raises ValueError (the run fails visibly)."""
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError as e:
        raise ValueError(f"{path.name} is not valid JSON") from e


def _load_list(config_dir: Path, name: str, key: str) -> list:
    """{key: [...]} from config_dir/name; missing file or key = []. A wrong shape raises, so rules never
    switch off silently."""
    data = _read_json(config_dir / name)
    if data is None:
        return []
    if not isinstance(data, dict):
        raise ValueError(f"{name}: top level must be an object")
    items = data.get(key, [])
    if not isinstance(items, list):
        raise ValueError(f"{name}: '{key}' must be a list")
    return items


def load_keywords(config_dir: Path = CONFIG_DIR) -> list[str]:
    """keywords.json {"keywords": [...]} -> keyword strings; missing = []."""
    return [k for k in _load_list(config_dir, "keywords.json", "keywords") if isinstance(k, str)]


def load_areas(config_dir: Path = CONFIG_DIR) -> list[dict]:
    """areas.json {"areas": [{"id", "name", "aliases"}]} -> valid areas; missing = []. Bad entries are skipped."""
    areas: list[dict] = []
    for a in _load_list(config_dir, "areas.json", "areas"):
        if not isinstance(a, dict):
            continue
        area_id, aliases = a.get("id"), a.get("aliases")
        if not isinstance(area_id, str) or not _AREA_ID.match(area_id) or not isinstance(aliases, list):
            continue
        area: dict = {"id": area_id}
        if isinstance(a.get("name"), str):
            area["name"] = a["name"]
        area["aliases"] = [x for x in aliases if isinstance(x, str)]
        areas.append(area)
    return areas
