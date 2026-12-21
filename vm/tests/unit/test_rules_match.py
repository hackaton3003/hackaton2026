"""Keyword and area matching (PRD IMP-2/3, AREA-2; CONTRACT §5.2)."""

import json
from pathlib import Path

import pytest

from rules import match
from rules.match import load_areas, load_keywords, match_areas, match_keywords, normalize

AREAS = [
    {"id": "a1", "name": "אתר צפון", "aliases": ["אתר צפון", "North Site", "الموقع الشمالي"]},
    {"id": "a2", "name": "מחסן", "aliases": ["מחסן", "Warehouse"]},
]


# --- normalize -------------------------------------------------------------


def test_normalize_strips_hebrew_niqqud_and_dagesh():
    assert normalize("דָּחוּף") == "דחוף"


def test_normalize_strips_hebrew_cantillation():
    assert normalize("בְּרֵאשִׁ֖ית") == "בראשית"


def test_normalize_keeps_maqaf():
    assert normalize("בית־ספר") == "בית־ספר"


def test_normalize_strips_arabic_harakat():
    assert normalize("عَاجِلٌ") == "عاجل"


def test_normalize_strips_tatweel():
    assert normalize("عـاجـل") == "عاجل"


def test_normalize_casefolds():
    assert normalize("EVACUATE Straße") == "evacuate strasse"


def test_normalize_nfkc():
    assert normalize("ｅｖａｃｕａｔｅ") == "evacuate"  # fullwidth
    assert normalize("ﬁre") == "fire"  # ligature


def test_normalize_strips_invisible_format_chars():
    # zero-width, bidi controls, soft hyphen (Unicode Cf)
    assert normalize("ד\u200bח\u200fו\u202eף") == "דחוף"
    assert normalize("evac\u00aduate\u2066") == "evacuate"


@pytest.mark.parametrize(
    "hidden",
    ["\u034f", "\ufe0f", "\u17b4", "\u115f", "\u3164", "\uffa0", "\u180b", "\U000e0001", "\u20dd"],
)
def test_default_ignorable_and_enclosing_marks_cannot_split_a_keyword(hidden):
    assert match_keywords(f"please evac{hidden}uate now", ["evacuate"]) == ["evacuate"]
    assert match_keywords(f"זה דח{hidden}וף", ["דחוף"]) == ["דחוף"]


@pytest.mark.parametrize("mark", ["\u08f0", "\u0898", "\ufe76", "\ufe70", "\ufe7f"])
def test_arabic_extended_and_presentation_marks_ignored(mark):
    assert match_keywords(f"هذا عا{mark}جل", ["عاجل"]) == ["عاجل"]


def test_normalize_keeps_composed_latin_accents():
    assert normalize("cafe\u0301") == normalize("café") == "café"


def test_normalize_collapses_whitespace():
    assert normalize("North \t\n  Site") == "north site"


def test_keyword_hidden_by_zero_width_still_matches():
    assert match_keywords("זה ד\u200bחוף", ["דחוף"]) == ["דחוף"]


def test_area_alias_across_line_wrap():
    assert match_areas("בעיה באתר\nצפון", AREAS) == [("a1", "אתר צפון")]


# --- match_keywords --------------------------------------------------------


def test_keyword_niqqud_in_text():
    assert match_keywords("זה דָּחוּף לבדוק", ["דחוף"]) == ["דחוף"]


def test_keyword_niqqud_in_keyword():
    assert match_keywords("זה דחוף לבדוק", ["דָּחוּף"]) == ["דָּחוּף"]


def test_keyword_tatweel_in_text():
    assert match_keywords("هذا عـاجـل بعض الشيء", ["عاجل"]) == ["عاجل"]


def test_keyword_harakat_in_text():
    assert match_keywords("هذا عَاجِل", ["عاجل"]) == ["عاجل"]


def test_keyword_case_insensitive():
    assert match_keywords("how to EVACUATE the building", ["evacuate"]) == ["evacuate"]
    assert match_keywords("evacuate now", ["Evacuate"]) == ["Evacuate"]


def test_keyword_is_substring():
    assert match_keywords("evacuation plan", ["evacuat"]) == ["evacuat"]


def test_keyword_no_match():
    assert match_keywords("all quiet", ["דחוף", "عاجل", "evacuate"]) == []


def test_keyword_returns_config_form_in_config_order_once():
    kws = ["evacuate", "דחוף", "evacuate"]
    assert match_keywords("דחוף: evacuate", kws) == ["evacuate", "דחוף"]


def test_keyword_blank_or_marks_only_never_matches():
    assert match_keywords("anything", ["", "   ", "\u05b8\u05bc", "\u0640"]) == []


def test_keyword_across_subject_body_attachment_text():
    text = "Subject line\nbody text\nattachment says evacuate"
    assert match_keywords(text, ["evacuate", "subject"]) == ["evacuate", "subject"]


# --- match_areas -----------------------------------------------------------


def test_area_alias_hebrew():
    assert match_areas("יש בעיה באתר צפון היום", AREAS) == [("a1", "אתר צפון")]


def test_area_alias_case_insensitive_english():
    assert match_areas("trouble at the NORTH SITE", AREAS) == [("a1", "North Site")]


def test_area_alias_arabic_with_harakat_and_tatweel():
    assert match_areas("مشكلة في المَوقـع الشمالي", AREAS) == [("a1", "الموقع الشمالي")]


def test_area_one_hit_per_area_first_alias_wins():
    text = "North Site, also known as אתר צפון; the warehouse too"
    assert match_areas(text, AREAS) == [("a1", "אתר צפון"), ("a2", "Warehouse")]


def test_area_no_match():
    assert match_areas("nothing here", AREAS) == []


def test_area_blank_aliases_ignored():
    areas = [{"id": "a3", "name": "x", "aliases": ["", "  ", "\u0640"]}]
    assert match_areas("anything", areas) == []


def test_area_duplicate_id_counted_once():
    areas = [{"id": "a1", "aliases": ["north"]}, {"id": "a1", "aliases": ["south"]}]
    assert match_areas("north and south", areas) == [("a1", "north")]


# --- config loading (missing = empty) -------------------------------------


def test_load_keywords_missing_is_empty(tmp_path):
    assert load_keywords(tmp_path) == []


def test_load_areas_missing_is_empty(tmp_path):
    assert load_areas(tmp_path) == []


def test_load_keywords_reads_contract_shape(tmp_path):
    (tmp_path / "keywords.json").write_text(json.dumps({"keywords": ["דחוף", "عاجل", "evacuate"]}), encoding="utf-8")
    assert load_keywords(tmp_path) == ["דחוף", "عاجل", "evacuate"]


@pytest.mark.parametrize("bad", [3, None, ["x"], {"text": "x"}])
def test_load_keywords_non_string_entry_raises(tmp_path, bad):
    (tmp_path / "keywords.json").write_text(json.dumps({"keywords": ["ok", bad]}), encoding="utf-8")
    with pytest.raises(ValueError):
        load_keywords(tmp_path)


def test_load_areas_reads_contract_shape_and_skips_bad_entries(tmp_path):
    data = {
        "areas": [
            AREAS[0],
            {"id": "bad", "aliases": ["x"]},  # id must match ^a[0-9]+$
            {"id": "a9", "aliases": "not a list"},
            "junk",
            {"id": "a4", "name": "n", "aliases": ["ok", 5]},
        ]
    }
    (tmp_path / "areas.json").write_text(json.dumps(data), encoding="utf-8")
    assert load_areas(tmp_path) == [AREAS[0], {"id": "a4", "name": "n", "aliases": ["ok"]}]


@pytest.mark.parametrize("name,loader", [("keywords.json", load_keywords), ("areas.json", load_areas)])
def test_load_invalid_json_raises(tmp_path, name, loader):
    (tmp_path / name).write_text("{not json", encoding="utf-8")
    with pytest.raises(ValueError):
        loader(tmp_path)


def test_load_empty_object_is_empty(tmp_path):
    (tmp_path / "keywords.json").write_text("{}", encoding="utf-8")
    (tmp_path / "areas.json").write_text("{}", encoding="utf-8")
    assert load_keywords(tmp_path) == []
    assert load_areas(tmp_path) == []


@pytest.mark.parametrize("body", ['["evacuate"]', '{"keywords": "evacuate"}', '"x"'])
def test_load_keywords_wrong_shape_raises(tmp_path, body):
    (tmp_path / "keywords.json").write_text(body, encoding="utf-8")
    with pytest.raises(ValueError):
        load_keywords(tmp_path)


@pytest.mark.parametrize("body", ["[]", '{"areas": {}}'])
def test_load_areas_wrong_shape_raises(tmp_path, body):
    (tmp_path / "areas.json").write_text(body, encoding="utf-8")
    with pytest.raises(ValueError):
        load_areas(tmp_path)


def test_default_config_dir_is_slash_config():
    assert str(match.CONFIG_DIR) == "/config"


# --- demo fixtures: keyword trigger iff expected (Gate 1, IMP-2) ----------

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "demo"


def _fixture_text(path):
    import email
    from email import policy

    msg = email.message_from_binary_file(path.open("rb"), policy=policy.default)
    parts = [str(msg.get("Subject", ""))]
    parts += [p.get_content() for p in msg.walk() if p.get_content_type() in ("text/plain", "text/html")]
    return "\n".join(parts)


@pytest.mark.skipif(not (FIXTURES / "expected.json").exists(), reason="fixtures/demo not generated")
def test_fixture_keyword_hits_match_expected():
    keywords = load_keywords(FIXTURES / "config")
    expected = json.loads((FIXTURES / "expected.json").read_text(encoding="utf-8"))
    wrong = [
        e["id"]
        for e in expected
        if bool(match_keywords(_fixture_text(FIXTURES / "eml" / f"{e['id']}.eml"), keywords))
        != ("keyword" in e["expected_triggers"])
    ]
    assert wrong == []
