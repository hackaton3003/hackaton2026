"""Ollama call, validation, clamping, Hebrew drift, retry (CONTRACT §5.3, AN-1/2/2b, mail-injection-guard)."""

import json
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest

from analyze.llm import Analysis, AnalysisFailed, BudgetExhausted, OllamaUnavailable, analyze, parse_reply
from forensics.model import Attribution, MailForAnalysis

TZ = timezone(timedelta(hours=2))

GOOD = {
    "summary_he": "העובד מדווח על אזהרה מפני תקיפה צפויה באתר.",
    "urgency": 6,
    "urgency_reason_he": "מבקש תגובה היום",
    "threat": 8,
    "threat_reason_he": "מתוארת התקפה צפויה",
    "distress": 3,
    "distress_reason_he": "הכותב נשמע רגוע",
}


def make_mail() -> MailForAnalysis:
    attr = Attribution(
        person_email="w@x", display_name_hint=None, via_account=None, method="direct",
        original_sent_at=datetime(2026, 12, 21, 9, 0, tzinfo=TZ), date_source="header",
        week_start=date(2026, 12, 20), subject="s", headers_text="", body_text="b",
    )
    return MailForAnalysis(gmail_id="m1", attribution=attr)


class FakeOllama:
    """Returns the queued replies in order; records requests."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.requests: list[dict] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(json.loads(request.content))
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        content = r if isinstance(r, str) else json.dumps(r, ensure_ascii=False)
        return httpx.Response(200, json={"message": {"role": "assistant", "content": content}, "done": True})

    def client(self):
        return httpx.Client(transport=httpx.MockTransport(self), base_url="http://ollama:11434")


def run(fake, tmp_path, ctx=None, settings=None):
    if settings is not None:
        (tmp_path / "settings.json").write_text(json.dumps(settings), encoding="utf-8")
    return analyze(make_mail(), ctx, client=fake.client(), config_dir=tmp_path)


# --- request shape ---------------------------------------------------------


def test_request_shape(tmp_path):
    fake = FakeOllama(GOOD)
    assert run(fake, tmp_path) == Analysis(**GOOD)
    (req,) = fake.requests
    assert req["model"] == "aya-expanse:8b"
    assert req["stream"] is False
    assert req["format"] == Analysis.model_json_schema()
    assert req["options"]["temperature"] == 0
    assert req["options"]["num_ctx"] == 8192
    assert 0 < req["options"]["num_predict"] <= 2048
    assert "tools" not in req and "think" not in req
    assert [m["role"] for m in req["messages"]] == ["system", "user"]


def test_model_from_settings_and_qwen3_no_think(tmp_path):
    fake = FakeOllama(GOOD)
    run(fake, tmp_path, settings={"model": "qwen3:8b"})
    assert fake.requests[0]["model"] == "qwen3:8b"
    assert fake.requests[0]["think"] is False


def test_qwen25_has_no_think_flag(tmp_path):
    fake = FakeOllama(GOOD)
    run(fake, tmp_path, settings={"model": "qwen2.5:7b"})
    assert "think" not in fake.requests[0]


def test_url_path_is_api_chat(tmp_path):
    seen = []

    def handler(request):
        seen.append(request.url.path)
        return httpx.Response(200, json={"message": {"content": json.dumps(GOOD)}})

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://ollama:11434")
    analyze(make_mail(), None, client=client, config_dir=tmp_path)
    assert seen == ["/api/chat"]


# --- validation and clamping ----------------------------------------------


def test_clamps_scores():
    a = parse_reply(json.dumps({**GOOD, "urgency": 15, "threat": -3, "distress": 10.0}))
    assert (a.urgency, a.threat, a.distress) == (10, 0, 10)


def test_truncates_long_strings_and_drops_unknown_fields():
    a = parse_reply(json.dumps({**GOOD, "summary_he": "א" * 1000, "threat_reason_he": "ב" * 400, "extra": "x"}))
    assert len(a.summary_he) == 800 and len(a.threat_reason_he) == 300
    assert not hasattr(a, "extra")


def test_oversize_reply_through_analyze_is_clamped_not_failed(tmp_path):
    # PR #5 review fix 7: clamp and truncate before pydantic validation, so an oversize reason never fails the mail.
    big = {**GOOD, "summary_he": "א" * 5000, "urgency_reason_he": "ב" * 2000, "threat_reason_he": "ג" * 301,
           "distress_reason_he": "ד" * 300, "urgency": 99, "threat": -7, "distress": "12"}
    fake = FakeOllama(big)
    a = run(fake, tmp_path)
    assert len(fake.requests) == 1  # accepted on the first attempt, no retry
    assert (len(a.summary_he), len(a.urgency_reason_he), len(a.threat_reason_he), len(a.distress_reason_he)) == (
        800, 300, 300, 300)
    assert (a.urgency, a.threat, a.distress) == (10, 0, 10)


def test_numeric_strings_accepted():
    assert parse_reply(json.dumps({**GOOD, "urgency": "7"})).urgency == 7


@pytest.mark.parametrize(
    "bad",
    [
        "not json",
        "[]",
        json.dumps({k: v for k, v in GOOD.items() if k != "distress"}),
        json.dumps({**GOOD, "threat": "high"}),
        json.dumps({**GOOD, "threat": True}),
        json.dumps({**GOOD, "summary_he": 5}),
        json.dumps({**GOOD, "summary_he": "   "}),
    ],
)
def test_invalid_replies(bad):
    assert parse_reply(bad) is None


# --- Hebrew drift ----------------------------------------------------------


@pytest.mark.parametrize("field", ["summary_he", "urgency_reason_he", "threat_reason_he", "distress_reason_he"])
def test_cjk_in_any_he_field_is_invalid(field):
    assert parse_reply(json.dumps({**GOOD, field: GOOD[field] + " 攻击"})) is None


def test_fullwidth_cjk_punctuation_is_invalid():
    assert parse_reply(json.dumps({**GOOD, "summary_he": GOOD["summary_he"] + "，"})) is None


def test_less_than_60_percent_hebrew_letters_is_invalid():
    assert parse_reply(json.dumps({**GOOD, "threat_reason_he": "attack expected soon at site אתר"})) is None


def test_hebrew_with_some_latin_names_is_valid():
    assert parse_reply(json.dumps({**GOOD, "summary_he": "ג'ון מ-North Site מדווח על אזהרה חמורה באתר הצפוני"}))


@pytest.mark.parametrize("field, text", [
    ("summary_he", "ג'ון סמית' מ-Acme Corporation ביקש את דו\"ח Q3 Financial Report עד יום ראשון"),
    ("threat_reason_he", "קובץ PDF מ-Microsoft Teams"),
    ("urgency_reason_he", "מבקש תשובה עד EOD דרך WhatsApp או Signal"),
])
def test_hebrew_with_latin_names_and_acronyms_is_valid(field, text):
    """PR #12 item 7: Latin names, acronyms and product names inside Hebrew don't count as drift."""
    assert parse_reply(json.dumps({**GOOD, field: text})) is not None


@pytest.mark.parametrize("field, text", [
    ("summary_he", "The worker reports a warning about an expected attack at the site."),
    ("summary_he", "العامل يبلغ عن تحذير من هجوم متوقع في الموقع"),
    ("threat_reason_he", "Attack expected"),
])
def test_english_or_arabic_answer_is_drift(field, text):
    assert parse_reply(json.dumps({**GOOD, field: text})) is None


def test_mostly_english_answer_across_fields_is_drift():
    """Each field passes alone (short), but together the answer is mostly English."""
    reply = {**GOOD, "summary_he": "Report: attack at North Gate. אזהרה", "urgency_reason_he": "Reply today ASAP",
             "threat_reason_he": "Attack expected soon", "distress_reason_he": "Calm, normal tone"}
    assert parse_reply(json.dumps(reply)) is None


def test_reason_without_letters_is_ok_but_summary_needs_text():
    assert parse_reply(json.dumps({**GOOD, "urgency_reason_he": "-"})) is not None


# --- retry -----------------------------------------------------------------


def test_retry_once_then_success(tmp_path):
    fake = FakeOllama("garbage", GOOD)
    assert run(fake, tmp_path).threat == 8
    assert len(fake.requests) == 2


def test_drift_then_success_and_retry_adds_hebrew_reminder(tmp_path):
    fake = FakeOllama({**GOOD, "summary_he": "这是摘要"}, GOOD)
    assert run(fake, tmp_path).summary_he == GOOD["summary_he"]
    first, second = fake.requests
    assert [m["role"] for m in first["messages"]] == ["system", "user"]
    assert [m["role"] for m in second["messages"]] == ["system", "user", "system"]
    assert "Hebrew" in second["messages"][2]["content"]


def test_two_invalid_replies_fail(tmp_path):
    fake = FakeOllama("garbage", {**GOOD, "summary_he": "English only summary"})
    with pytest.raises(AnalysisFailed):
        run(fake, tmp_path)
    assert len(fake.requests) == 2


def test_transport_error_retried_then_unavailable(tmp_path):
    fake = FakeOllama(httpx.ConnectError("refused"), httpx.ConnectError("refused"))
    with pytest.raises(OllamaUnavailable):
        run(fake, tmp_path)
    assert len(fake.requests) == 2


def test_transport_error_then_success(tmp_path):
    fake = FakeOllama(httpx.ReadTimeout("slow"), GOOD)
    assert run(fake, tmp_path).threat == 8


def test_read_timeout_twice_fails_the_mail_not_the_run(tmp_path):
    fake = FakeOllama(httpx.ReadTimeout("slow"), httpx.ReadTimeout("slow"))
    with pytest.raises(AnalysisFailed):
        run(fake, tmp_path)


def test_http_500_twice_fails_the_mail(tmp_path):
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500)), base_url="http://o")
    with pytest.raises(AnalysisFailed):
        analyze(make_mail(), None, client=client, config_dir=tmp_path)


def test_connect_timeout_is_unavailable(tmp_path):
    fake = FakeOllama(httpx.ConnectTimeout("x"), httpx.ConnectTimeout("x"))
    with pytest.raises(OllamaUnavailable):
        run(fake, tmp_path)


def test_deadline_passed_raises_budget_exhausted_without_request(tmp_path):
    import time

    fake = FakeOllama(GOOD)
    with pytest.raises(BudgetExhausted):
        analyze(make_mail(), None, client=fake.client(), config_dir=tmp_path, deadline=time.monotonic() - 1)
    assert fake.requests == []


def test_deadline_caps_request_timeout(tmp_path):
    import time

    seen = []

    def handler(request):
        seen.append(request.extensions["timeout"]["read"])
        return httpx.Response(200, json={"message": {"content": json.dumps(GOOD)}})

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://o")
    analyze(make_mail(), None, client=client, config_dir=tmp_path, deadline=time.monotonic() + 30)
    assert 0 < seen[0] <= 30


def test_request_timeouts_follow_sched8(tmp_path):
    """SCHED-8: each Ollama call is capped at 120 s, the connect at 10 s, so an unreachable Ollama fails fast."""
    from analyze.llm import CONNECT_TIMEOUT_S, TIMEOUT_S

    seen = []

    def handler(request):
        seen.append(request.extensions["timeout"])
        return httpx.Response(200, json={"message": {"content": json.dumps(GOOD)}})

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://o")
    analyze(make_mail(), None, client=client, config_dir=tmp_path)
    assert (TIMEOUT_S, CONNECT_TIMEOUT_S) == (120.0, 10.0)
    assert seen[0]["read"] == TIMEOUT_S and seen[0]["connect"] == CONNECT_TIMEOUT_S


def test_http_404_model_missing_counts_as_unavailable(tmp_path):
    resp = httpx.Response(404, json={"error": "model 'x' not found"})
    client = httpx.Client(transport=httpx.MockTransport(lambda r: resp), base_url="http://o")
    with pytest.raises(OllamaUnavailable):
        analyze(make_mail(), None, client=client, config_dir=tmp_path)


def test_retry_cut_short_by_the_deadline_stays_pending(tmp_path):
    """PR #12 item 6: the first reply is invalid, the retry gets only what the deadline leaves and times out:
    BudgetExhausted (pending, IN-7), never AnalysisFailed (failed for good)."""
    import time

    fake = FakeOllama("garbage", httpx.ReadTimeout("cut by the deadline"))
    with pytest.raises(BudgetExhausted):
        analyze(make_mail(), None, client=fake.client(), config_dir=tmp_path, deadline=time.monotonic() + 30)


def test_timeout_with_the_full_120_s_still_fails_the_mail(tmp_path):
    """Without a deadline cut, a read timeout is this mail's own problem (D45): failed, not pending forever."""
    import time

    fake = FakeOllama(httpx.ReadTimeout("slow"), httpx.ReadTimeout("slow"))
    with pytest.raises(AnalysisFailed):
        analyze(make_mail(), None, client=fake.client(), config_dir=tmp_path, deadline=time.monotonic() + 400)


def test_connect_timeout_under_a_deadline_cut_is_still_ollama_down(tmp_path):
    """Re-review: a dead Ollama near the end of a run is OLLAMA_DOWN, not a quiet deadline stop."""
    import time

    fake = FakeOllama(httpx.ConnectTimeout("down"), httpx.ConnectTimeout("down"))
    with pytest.raises(OllamaUnavailable):
        analyze(make_mail(), None, client=fake.client(), config_dir=tmp_path, deadline=time.monotonic() + 30)
