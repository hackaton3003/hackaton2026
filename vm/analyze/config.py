"""Analysis config from /config (CONTRACT §3): model + distress threshold, and the operator context (PROF-3).

A missing file means defaults / no context. Invalid JSON or a wrong top-level shape raises ValueError, so the run
fails visibly instead of analyzing with silently wrong settings.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from rules.match import CONFIG_DIR, load_areas

DEFAULT_MODEL = "aya-expanse:8b"
DEFAULT_DISTRESS_THRESHOLD = 6
NOTES_MAX = 500  # PROF-2
AREA_NAME_MAX = 100  # not in the PRD; area names are short labels (D100)


@dataclass(frozen=True)
class Settings:
    model: str = DEFAULT_MODEL
    distress_threshold: int = DEFAULT_DISTRESS_THRESHOLD


def _read_object(path: Path) -> dict:
    """JSON object from path; missing = {}."""
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise ValueError(f"{path.name} is not valid JSON") from e
    if not isinstance(data, dict):
        raise ValueError(f"{path.name}: top level must be an object")
    return data


def load_settings(config_dir: Path = CONFIG_DIR) -> Settings:
    """settings.json {"model", "distress_threshold"}; a missing or bad value falls back to its default."""
    data = _read_object(config_dir / "settings.json")
    model = data.get("model")
    thr = data.get("distress_threshold")
    return Settings(
        model=model.strip() if isinstance(model, str) and model.strip() else DEFAULT_MODEL,
        distress_threshold=thr
        if isinstance(thr, int) and not isinstance(thr, bool) and 0 <= thr <= 10
        else DEFAULT_DISTRESS_THRESHOLD,
    )


def load_operator_context(person_email: str, config_dir: Path = CONFIG_DIR):
    """OperatorContext for this person from people-context.json + the area name from areas.json, or None.

    None when the person has neither a known current area nor notes (the block is then left out).
    """
    from analyze.llm import OperatorContext  # avoid an import cycle

    people = _read_object(config_dir / "people-context.json").get("people", {})
    if not isinstance(people, dict):
        raise ValueError("people-context.json: 'people' must be an object")
    key = person_email.strip().lower()
    entry = next((v for k, v in people.items() if isinstance(k, str) and k.strip().lower() == key), None)
    if not isinstance(entry, dict):
        return None

    area_name = None
    area_id = entry.get("current_area_id")
    if isinstance(area_id, str) and area_id:
        area_name = next((a.get("name") for a in load_areas(config_dir) if a["id"] == area_id), None)
    notes = entry.get("notes_he")
    notes = notes[:NOTES_MAX] if isinstance(notes, str) and notes.strip() else None
    area_name = area_name[:AREA_NAME_MAX] if isinstance(area_name, str) and area_name.strip() else None

    if area_name is None and notes is None:
        return None
    return OperatorContext(current_area_name=area_name, notes_he=notes)
