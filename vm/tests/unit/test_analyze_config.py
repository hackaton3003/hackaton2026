"""Settings and operator context from /config (CONTRACT §3, PROF-3)."""

import json

import pytest

from analyze.config import AREA_NAME_MAX, DEFAULT_MODEL, NOTES_MAX, load_operator_context, load_settings


def write(d, name, obj):
    (d / name).write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")


def test_settings_missing_gives_defaults(tmp_path):
    s = load_settings(tmp_path)
    assert (s.model, s.distress_threshold) == (DEFAULT_MODEL, 6)
    assert DEFAULT_MODEL == "aya-expanse:8b"


def test_settings_read(tmp_path):
    write(tmp_path, "settings.json", {"model": "qwen3:8b", "distress_threshold": 7})
    s = load_settings(tmp_path)
    assert (s.model, s.distress_threshold) == ("qwen3:8b", 7)


def test_settings_partial_and_bad_values_fall_back(tmp_path):
    write(tmp_path, "settings.json", {"model": "", "distress_threshold": "high"})
    s = load_settings(tmp_path)
    assert (s.model, s.distress_threshold) == (DEFAULT_MODEL, 6)


def test_settings_invalid_json_raises(tmp_path):
    (tmp_path / "settings.json").write_text("{", encoding="utf-8")
    with pytest.raises(ValueError):
        load_settings(tmp_path)


AREAS = {"areas": [{"id": "a1", "name": "אתר צפון", "aliases": ["אתר צפון"]}]}
PEOPLE = {"people": {"worker1@example.com": {"current_area_id": "a1", "notes_he": "כותב קצר ורשמי"}}}


def test_context_missing_files_is_none(tmp_path):
    assert load_operator_context("worker1@example.com", tmp_path) is None


def test_context_with_area_name_and_notes(tmp_path):
    write(tmp_path, "areas.json", AREAS)
    write(tmp_path, "people-context.json", PEOPLE)
    ctx = load_operator_context("worker1@example.com", tmp_path)
    assert ctx.current_area_name == "אתר צפון"
    assert ctx.notes_he == "כותב קצר ורשמי"


def test_context_lookup_is_case_insensitive_on_email(tmp_path):
    write(tmp_path, "people-context.json", PEOPLE)
    assert load_operator_context("Worker1@Example.COM", tmp_path).notes_he == "כותב קצר ורשמי"


def test_context_unknown_person_is_none(tmp_path):
    write(tmp_path, "areas.json", AREAS)
    write(tmp_path, "people-context.json", PEOPLE)
    assert load_operator_context("other@example.com", tmp_path) is None


def test_context_unknown_area_id_drops_area(tmp_path):
    write(tmp_path, "people-context.json", {"people": {"w@x": {"current_area_id": "a9", "notes_he": "n"}}})
    ctx = load_operator_context("w@x", tmp_path)
    assert (ctx.current_area_name, ctx.notes_he) == (None, "n")


def test_context_empty_entry_is_none(tmp_path):
    write(tmp_path, "people-context.json", {"people": {"w@x": {"current_area_id": None, "notes_he": ""}}})
    assert load_operator_context("w@x", tmp_path) is None


def test_context_notes_capped_at_500(tmp_path):
    write(tmp_path, "people-context.json", {"people": {"w@x": {"notes_he": "א" * 700}}})
    assert len(load_operator_context("w@x", tmp_path).notes_he) == 500


def test_context_area_name_capped(tmp_path):
    write(tmp_path, "areas.json", {"areas": [{"id": "a1", "name": "צ" * 300, "aliases": []}]})
    write(tmp_path, "people-context.json", {"people": {"w@x": {"current_area_id": "a1"}}})
    assert len(load_operator_context("w@x", tmp_path).current_area_name) == AREA_NAME_MAX


def test_operator_context_model_rejects_oversize_values():
    # PR #5 review fix 7: the model itself caps both fields; load_operator_context truncates before building it.
    from pydantic import ValidationError

    from analyze.llm import OperatorContext

    OperatorContext(current_area_name="א" * AREA_NAME_MAX, notes_he="ב" * NOTES_MAX)
    with pytest.raises(ValidationError):
        OperatorContext(notes_he="ב" * (NOTES_MAX + 1))
    with pytest.raises(ValidationError):
        OperatorContext(current_area_name="א" * (AREA_NAME_MAX + 1))
