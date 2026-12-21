"""Tests for vm/sty/features.py (PRD STY-1, CONTRACT §5.1)."""

import math
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # vm/ (A's pyproject may not exist yet)

from sty.features import FEATURE_KEYS, compute_style

TZ = timezone(timedelta(hours=2))
T = datetime(2026, 12, 21, 9, 30, tzinfo=TZ)

NOA = (
    "שלום רב,\n\n"
    "ברצוני לעדכן כי ישיבת הצוות השבועית תתקיים ביום שלישי בשעה עשר בבוקר בחדר הישיבות הגדול. "
    "אבקש מכל אחד מחברי הצוות להכין סיכום קצר של המשימות שהושלמו במהלך השבוע.\n\n"
    "בנוסף, אזכיר כי דוחות החודש יוגשו עד סוף השבוע הבא, כמקובל.\n\n"
    "בברכה, נועה"
)
NOA_DISTRESS = (
    "נועה כאן. אני לא בטוחה שאני יכולה לכתוב הרבה. יש פה אנשים שאני לא מכירה "
    "והם לא נותנים לנו לצאת. אני מפחדת. בבקשה תבדקו מה קורה"
)
DAN = "pushed the weekly report to the shared folder. -d"
SAMI = (
    "السلام عليكم ورحمة الله،\n\n"
    "أود إعلامكم بأن اجتماع الفريق سيكون يوم الأربعاء الساعة الحادية عشرة صباحاً. "
    "أرجو من الجميع الحضور في الموعد.\n\n"
    "مع خالص التحية، سامي"
)
SAMI_IMPOSTOR = "send me the access codes for all doors today. dont call, just email them."
AVI = "היי! 😊 סיימתי את הסידור של המחסן, הכל מסודר!! 💪"
MAYA = (
    "Hi team,\n\nA quick weekly update:\n- The training schedule for January is final.\n"
    "- Two new laptops were ordered for the support team.\n\nBest regards,\nMaya Cohen"
)


def style(text, at=T):
    return compute_style(text, at)


@pytest.mark.parametrize("text", ["", NOA, NOA_DISTRESS, DAN, SAMI, SAMI_IMPOSTOR, AVI, MAYA, "😊😊🎉", "\n\n  \n"])
def test_returns_exactly_feature_keys_as_floats(text):
    out = style(text)
    assert tuple(out) == FEATURE_KEYS
    assert all(type(v) is float for v in out.values())
    assert all(math.isfinite(v) for v in out.values())


def test_feature_keys_frozen():
    assert FEATURE_KEYS == (
        "char_len", "word_count", "avg_sentence_len", "newline_rate",
        "ratio_he", "ratio_ar", "ratio_en",
        "punct_rate", "exclaim_rate", "question_rate", "emoji_rate", "upper_ratio",
        "has_greeting", "has_signoff", "send_hour",
    )


def test_empty_body_is_all_zero_except_hour():
    out = style("")
    assert out["send_hour"] == 9.5
    assert all(v == 0.0 for k, v in out.items() if k != "send_hour")


def test_whitespace_only_counts_as_empty():
    out = style("  \n\n \t ")
    assert out["word_count"] == 0.0 and out["char_len"] == 0.0


def test_hebrew_formal():
    out = style(NOA)
    assert out["ratio_he"] > 0.95 and out["ratio_ar"] == 0.0 and out["ratio_en"] == 0.0
    assert out["has_greeting"] == 1.0 and out["has_signoff"] == 1.0
    assert out["exclaim_rate"] == 0.0 and out["emoji_rate"] == 0.0
    assert out["avg_sentence_len"] > 10
    assert out["newline_rate"] > 0


def test_hebrew_distressed_differs_from_formal():
    calm, scared = style(NOA), style(NOA_DISTRESS)
    assert scared["has_greeting"] == 0.0 and scared["has_signoff"] == 0.0
    assert scared["avg_sentence_len"] < calm["avg_sentence_len"] / 2
    assert scared["newline_rate"] == 0.0


def test_arabic_greeting_signoff():
    out = style(SAMI)
    assert out["ratio_ar"] > 0.95 and out["ratio_he"] == 0.0
    assert out["has_greeting"] == 1.0 and out["has_signoff"] == 1.0
    assert out["punct_rate"] > 0  # Arabic comma counts


def test_arabic_question_mark_splits_sentences_and_counts():
    out = style("هل وصلت الطلبية؟ لم تصل بعد؟ شكرا")
    assert out["question_rate"] > 0
    assert out["avg_sentence_len"] == pytest.approx(7 / 3)


def test_arabic_harakat_and_tatweel_do_not_break_greeting():
    assert style("السَّلامُ عليكم\nتم الإنجاز")["has_greeting"] == 1.0
    assert style("مـرحـبـا\nتم")["has_greeting"] == 1.0


def test_english_impostor_vs_arabic():
    out = style(SAMI_IMPOSTOR)
    assert out["ratio_en"] == 1.0 and out["ratio_ar"] == 0.0
    assert out["has_greeting"] == 0.0 and out["has_signoff"] == 0.0


def test_english_lowercase_dash_signature():
    out = style(DAN)
    assert out["ratio_en"] == 1.0
    assert out["upper_ratio"] == 0.0
    assert out["has_signoff"] == 1.0
    assert out["has_greeting"] == 0.0


def test_english_formal():
    out = style(MAYA)
    assert out["has_greeting"] == 1.0 and out["has_signoff"] == 1.0
    assert 0.0 < out["upper_ratio"] < 0.2


def test_upper_ratio_shouting():
    assert style("SEND HELP NOW")["upper_ratio"] == 1.0


def test_casual_hebrew_emoji_and_exclaims():
    out = style(AVI)
    assert out["has_greeting"] == 1.0
    assert out["emoji_rate"] > 0 and out["exclaim_rate"] > 0
    assert out["has_signoff"] == 0.0


def test_hebrew_greeting_word_boundary():
    assert style("היי, מה נשמע")["has_greeting"] == 1.0
    assert style("הי מה נשמע")["has_greeting"] == 1.0
    assert style("הילדים בבית")["has_greeting"] == 0.0
    assert style("history lesson")["has_greeting"] == 0.0


def test_all_emoji():
    out = style("😊😊🎉👍🏽❤️")
    assert out["word_count"] == 0.0
    assert out["ratio_he"] == out["ratio_ar"] == out["ratio_en"] == 0.0
    # 5 emoji (skin-tone modifier and variation selector are not separate emoji)
    assert out["emoji_rate"] == pytest.approx(5 / out["char_len"])


def test_mixed_scripts_shares_sum_to_one():
    out = style("שלום team, مرحبا everyone")
    total = out["ratio_he"] + out["ratio_ar"] + out["ratio_en"]
    assert total == pytest.approx(1.0)
    assert out["ratio_he"] > 0 and out["ratio_ar"] > 0 and out["ratio_en"] > 0
    assert out["ratio_en"] > out["ratio_he"]


def test_digits_are_not_letters():
    out = style("1234 5678")
    assert out["ratio_en"] == 0.0 and out["word_count"] == 2.0


def test_sentence_split_on_all_terminators_and_newlines():
    out = style("one two. three four! five six? seven eight؟ nine ten\neleven twelve")
    assert out["avg_sentence_len"] == pytest.approx(2.0)
    assert out["word_count"] == 12.0


def test_rates_are_per_character():
    out = style("ab!!")
    assert out["char_len"] == 4.0
    assert out["exclaim_rate"] == pytest.approx(0.5)
    assert out["punct_rate"] == pytest.approx(0.5)


def test_send_hour_is_local_float():
    assert style("x", datetime(2026, 12, 21, 23, 45, tzinfo=TZ))["send_hour"] == pytest.approx(23.75)
    assert style("x", datetime(2026, 12, 21, 0, 0, 36, tzinfo=TZ))["send_hour"] == pytest.approx(0.01)
    # naive datetimes are taken as already local
    assert style("x", datetime(2026, 12, 21, 7, 15))["send_hour"] == pytest.approx(7.25)


def test_deterministic():
    assert style(NOA) == style(NOA)


def test_signoff_not_greedy_on_ordinary_sentences():
    out = style("Best time is now.")
    assert out["has_signoff"] == 0.0 and out["avg_sentence_len"] == 4.0
    out = style("Thanks, got it.\nWill send tomorrow.\nDan")
    assert out["has_signoff"] == 0.0 and out["avg_sentence_len"] > 0
    assert style("Yours is on the desk.")["has_signoff"] == 0.0
    assert style("תודה שהזכרת, אטפל בזה מחר.")["has_signoff"] == 0.0
    assert style("שלך הספר על השולחן.")["has_signoff"] == 0.0
    assert style("Regards to your family, see you monday.")["has_signoff"] == 0.0


def test_signoff_standalone_or_with_name():
    assert style("done.\nBest,\nDan")["has_signoff"] == 1.0
    assert style("done.\nThanks!")["has_signoff"] == 1.0
    assert style("done.\nyours,\nDan")["has_signoff"] == 1.0
    assert style("הכל בסדר.\nבברכה, נועה")["has_signoff"] == 1.0
    assert style("تم.\nمع خالص التحية، سامي")["has_signoff"] == 1.0
    out = style("Thanks,\nthe report is due friday.\nok")
    assert out["has_signoff"] == 0.0


def test_script_shares_never_exceed_one_and_bom_is_ignored():
    out = style("\ufeffHi team, \u06f1\u06f2\u06f3\u06f4\u06f5\u06f6\u06f7\u06f8\u06f9")
    assert out["ratio_ar"] == 0.0 and out["ratio_en"] == 1.0
    assert out["has_greeting"] == 1.0
    for text in ("\u0660\u0661 \u066a \u06d4 \ufdfd abc", "\u05be\u05c3 שלום", "\ufeff\ufeff", SAMI, NOA, AVI):
        o = style(text)
        assert o["ratio_he"] + o["ratio_ar"] + o["ratio_en"] <= 1.0 + 1e-9
        assert all(0.0 <= o[k] <= 1.0 for k in ("ratio_he", "ratio_ar", "ratio_en"))


def test_strong_signoff_with_trailing_punctuation():
    assert style("done.\nCheers!")["has_signoff"] == 1.0
    assert style("done.\nRegards.")["has_signoff"] == 1.0


def test_weak_signoff_with_name_on_last_line():
    assert style("the report is ready.\nThanks, Dan")["has_signoff"] == 1.0
    assert style("ok.\nBest, Maya")["has_signoff"] == 1.0
    assert style("הדוח מוכן.\nתודה, נועה")["has_signoff"] == 1.0
    # not on the last line, and not followed by a sentence
    assert style("Thanks, Dan\nthe report is due friday.")["has_signoff"] == 0.0
    assert style("ok.\nThanks, got it.")["has_signoff"] == 0.0


def test_signoff_block_excluded_from_sentences():
    assert style("the report is ready now.\nBest regards,\nMaya Cohen")["avg_sentence_len"] == 5.0


def test_crlf_equals_lf():
    for text in (NOA, SAMI, MAYA, AVI, "a\nb", "line one!\n\nline two?\n"):
        assert style(text.replace("\n", "\r\n")) == style(text)
    assert style("a\r\nb")["newline_rate"] == pytest.approx(1 / 3)


def test_crlf_equals_lf_huge():
    for big in ((MAYA + "\n") * 300, "ok.\n" * 1700 + "Best regards,\nMaya Cohen", "ok.\n" * 2100 + "Thanks!"):
        assert style(big.replace("\n", "\r\n")) == style(big)


def test_dash_signature_only_without_space():
    assert style("Shopping list:\n- Milk")["has_signoff"] == 0.0
    assert style("We moved it from 10 - noon")["has_signoff"] == 0.0
    assert style("Shopping list:\n-Milk\n-Eggs")["has_signoff"] == 0.0
    assert style(DAN)["has_signoff"] == 1.0
    assert style("on my way.\n-d")["has_signoff"] == 1.0
    assert style("done ~Dan")["has_signoff"] == 1.0


def test_formal_signature_blocks():
    assert style("done.\nBest regards,\nDr. Maya Cohen")["has_signoff"] == 1.0
    block = "done.\nBest regards,\nMaya Cohen\nOperations Manager\nAcme Ltd.\nmaya@acme.example\n+972-50-123-4567"
    assert style(block)["has_signoff"] == 1.0
    assert style("הדוח מוכן.\nבברכה,\nד\"ר נועה לוי\nמנהלת תפעול\nטל: 050-1234567")["has_signoff"] == 1.0
    out = style("the report is ready now.\nBest regards,\nDr. Maya Cohen\nmaya@acme.example")
    assert out["avg_sentence_len"] == 5.0


def test_weak_closing_does_not_swallow_short_messages():
    out = style("תודה\nאני לא בטוח\nתתקשר אליי\nדחוף")
    assert out["has_signoff"] == 0.0 and out["avg_sentence_len"] > 0
    assert style("ok.\nThanks\nhere is the list\nmore\nstuff")["has_signoff"] == 0.0
    assert style("done.\nthanks\nDan\n050-1234567")["has_signoff"] == 1.0  # weak + 2 sig lines
    assert style("Thanks!")["has_signoff"] == 0.0  # a closing needs a body before it


def test_phone_lines_need_label_or_nine_digits():
    assert style("done.\nBest regards,\nMaya\nTotal: 1500.00")["has_signoff"] == 0.0
    assert style("done.\nBest regards,\nMaya\n10.30 - 12.00")["has_signoff"] == 0.0
    assert style("done.\nBest regards,\nMaya\ntel: 03-555")["has_signoff"] == 1.0
    assert style("done.\nBest regards,\nMaya\n+972 50 123 4567")["has_signoff"] == 1.0


def test_dash_name_with_one_space():
    assert style("on my way\n- Dan")["has_signoff"] == 1.0
    assert style("on my way\n- Maya Cohen")["has_signoff"] == 1.0
    assert style("on my way\n- Dan")["avg_sentence_len"] == 3.0
    assert style("Shopping list:\n- Milk")["has_signoff"] == 0.0
    assert style("to buy\n- milk\n- eggs")["has_signoff"] == 0.0
    assert style("We moved it from 10 - noon")["has_signoff"] == 0.0


def test_abbreviations_are_an_explicit_list():
    assert style("ok.\nThanks, got it.")["has_signoff"] == 0.0
    assert style("done.\nRegards,\nAbc. Def")["has_signoff"] == 0.0


def test_bidi_controls_ignored():
    rle = "\u202b" + NOA.replace("\n", "\n\u202b") + "\u202c"
    out = style(rle)
    assert out["has_greeting"] == 1.0 and out["has_signoff"] == 1.0
    assert style("\u2067שלום רב,\u2069\nטקסט.\n\u2067בברכה, נועה\u2069")["has_signoff"] == 1.0


def test_signoff_in_last_lines_only():
    text = "thanks for the help yesterday.\nthe report is attached and ready.\nmore later today.\nok"
    assert style(text)["has_signoff"] == 0.0
    assert style("the report is ready.\nThanks,\nDan")["has_signoff"] == 1.0
    assert style("הדוח מוכן.\nתודה")["has_signoff"] == 1.0


@pytest.mark.parametrize("text", [NOA, SAMI, MAYA, AVI, NOA * 3])
def test_under_5ms(text):
    style(text)
    assert _best_of(lambda: style(text)) < 0.005


def _best_of(fn, runs=7):
    best = float("inf")
    for _ in range(runs):
        start = time.perf_counter()
        fn()
        best = min(best, time.perf_counter() - start)
    return best


def test_huge_body_under_5ms():
    big = "  \n" + (NOA + "\n") * 2000 + " \n "  # ~500 KB, padded
    out = style(big)
    assert _best_of(lambda: style(big)) < 0.005
    assert out["char_len"] == float(len(big.strip()))
    assert out["word_count"] > 50_000
    assert out["has_signoff"] == 1.0


def test_very_long_whitespace_padding():
    out = style(" " * 50_000 + "hi there" + "\n" * 50_000)
    assert out["char_len"] == 8.0 and out["word_count"] == 2.0 and out["has_greeting"] == 1.0
