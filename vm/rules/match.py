"""Keyword and area matching in code, never by the model (PRD IMP-2/3, AREA-2; CONTRACT §5.2).

text = subject + "\\n" + body_text + "\\n" + attachment text.
Implemented in PR 2a.
"""


def normalize(s: str) -> str:
    """NFKC + strip Hebrew niqqud/cantillation, Arabic harakat, tatweel + casefold."""
    raise NotImplementedError


def match_keywords(text: str, keywords: list[str]) -> list[str]:
    """Keywords that occur as a normalized, case-insensitive substring of text."""
    raise NotImplementedError


def match_areas(text: str, areas: list[dict]) -> list[tuple[str, str]]:
    """[(area_id, alias)], at most one per area."""
    raise NotImplementedError
