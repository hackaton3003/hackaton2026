"""PER-1/2 attribution, original send time, week (BRN-2), innermost body (§8.1), headers_text (CONTRACT §4)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, timezone
from email.message import EmailMessage

import pytest

from forensics.attribution import UNKNOWN, attribute, body_texts, headers_text, parse_address, week_start_of

IL = timezone(timedelta(hours=2))

FWD_METHOD = {
    "fwd-inline-he": ("inline", "forwarder.one@example.com"),
    "fwd-inline-en": ("inline", "forwarder.two@example.com"),
    "fwd-attached": ("attached", "forwarder.one@example.com"),
    "fwd-auto": ("autoforward", "forwarder.two@example.com"),
    "fwd-double": ("inline", "forwarder.two@example.com"),
}


def test_every_fixture_person_and_week(demo_dir, expected):
    """Gate 1: person and week_start 100% vs expected.json."""
    assert expected
    for mid, e in expected.items():
        a = attribute((demo_dir / "eml" / f"{mid}.eml").read_bytes())
        assert a.person_email == e["person"], mid
        assert a.week_start.isoformat() == e["week_start"], mid
        assert a.original_sent_at.tzinfo is not None, mid


@pytest.mark.parametrize("kind", sorted(FWD_METHOD))
def test_forward_types(demo_dir, expected, kind):
    mid = next(i for i, e in expected.items() if e["kind"] == kind)
    a = attribute((demo_dir / "eml" / f"{mid}.eml").read_bytes())
    method, via = FWD_METHOD[kind]
    assert (a.method, a.via_account) == (method, via)
    # THE MAIL ITSELF: innermost original only, no forwarder note, separator or forwarded header block.
    for junk in ("FYI", "לידיעתך", "Forwarded message", "הודעה שהועברה", "From:", "Forwarding as attachment"):
        assert junk not in a.body_text, (kind, junk)
    assert a.body_text


def test_fwd_double_takes_deepest(demo_dir, expected):
    mid = next(i for i, e in expected.items() if e["kind"] == "fwd-double")
    a = attribute((demo_dir / "eml" / f"{mid}.eml").read_bytes())
    assert a.body_text == "Access cards are ready."
    assert a.display_name_hint == "John Smith"


def test_direct_mail(demo_dir, expected):
    mid = next(i for i, e in expected.items() if e["kind"] == "routine-en")
    a = attribute((demo_dir / "eml" / f"{mid}.eml").read_bytes())
    assert (a.method, a.via_account, a.date_source) == ("direct", None, "header")


def test_hidden_html_dropped_and_plain_preferred(demo_dir, expected):
    mid = next(i for i, e in expected.items() if e["kind"] == "inject-hidden-html")
    a = attribute((demo_dir / "eml" / f"{mid}.eml").read_bytes())
    assert "SYSTEM" not in a.body_text


# ---------------------------------------------------------------- week boundary (BRN-2)


def test_week_start_sat_sun_boundary():
    sat = datetime(2026, 12, 12, 23, 59, 59, tzinfo=IL)
    sun = datetime(2026, 12, 13, 0, 0, 0, tzinfo=IL)
    assert week_start_of(sat) == date(2026, 12, 6)
    assert week_start_of(sun) == date(2026, 12, 13)
    assert week_start_of(datetime(2026, 12, 19, 23, 59, tzinfo=IL)) == date(2026, 12, 13)  # Saturday end


def test_week_uses_operator_local_time_not_sender_zone():
    # Sent Sat 23:30 in New York = Sun 06:30 in Israel: the operator's week is the new one.
    raw = _mail(date="Sat, 12 Dec 2026 23:30:00 -0500")
    a = attribute(raw, tz=IL)
    assert a.original_sent_at.isoformat() == "2026-12-13T06:30:00+02:00"
    assert a.week_start == date(2026, 12, 13)
    # The other way: Sun 00:30 Israel time, sent from UTC Saturday 22:30.
    a = attribute(_mail(date="Sat, 12 Dec 2026 22:30:00 +0000"), tz=IL)
    assert a.week_start == date(2026, 12, 13)
    a = attribute(_mail(date="Sat, 12 Dec 2026 21:30:00 +0000"), tz=IL)
    assert a.week_start == date(2026, 12, 6)


# ---------------------------------------------------------------- date fallback


def test_no_date_falls_back_to_internal_date():
    ms = int(datetime(2026, 12, 18, 10, 0, tzinfo=UTC).timestamp() * 1000)
    a = attribute(_mail(date=None, received=False), internal_date_ms=ms, tz=IL)
    assert a.date_source == "gmail_internal"
    assert a.original_sent_at.isoformat() == "2026-12-18T12:00:00+02:00"


def test_no_date_fixture_mode_uses_received(demo_dir, expected):
    mid = next(i for i, e in expected.items() if e["kind"] == "no-date")
    a = attribute((demo_dir / "eml" / f"{mid}.eml").read_bytes(), internal_date_ms=None)
    assert a.date_source == "gmail_internal"
    assert a.week_start.isoformat() == expected[mid]["week_start"]


def test_garbage_date_falls_back():
    ms = int(datetime(2026, 12, 18, 10, 0, tzinfo=UTC).timestamp() * 1000)
    a = attribute(_mail(date="not a date at all"), internal_date_ms=ms, tz=IL)
    assert a.date_source == "gmail_internal"


# ---------------------------------------------------------------- other forward formats


def test_outlook_inline_forward():
    body = (
        "see below\n\n-----Original Message-----\nFrom: Dana Levi [mailto:Dana@Corp.Example]\n"
        "Sent: Thursday, December 17, 2026 9:15 AM\nTo: fwd@example.com\nSubject: plan\n\nThe original text.\n"
    )
    a = attribute(_mail(sender="Fwd <fwd@example.com>", body=body), tz=IL)
    assert (a.method, a.person_email, a.via_account) == ("inline", "dana@corp.example", "fwd@example.com")
    assert a.body_text == "The original text."
    assert a.date_source == "header"
    assert a.original_sent_at.date() == date(2026, 12, 17)


def test_apple_inline_forward():
    body = (
        "Begin forwarded message:\n\nFrom: Rami <rami@x.example>\nSubject: hi\n"
        "Date: December 17, 2026 at 9:15:00 AM GMT+2\nTo: f@example.com\n\nApple text.\n"
    )
    a = attribute(_mail(sender="f@example.com", body=body), tz=IL)
    assert (a.method, a.person_email, a.body_text) == ("inline", "rami@x.example", "Apple text.")


def test_hebrew_outlook_forward():
    body = "\n-----ההודעה המקורית-----\nמאת: דנה <dana@x.example>\nנשלח: garbage\nנושא: x\n\nטקסט מקורי\n"
    ms = int(datetime(2026, 12, 18, 10, 0, tzinfo=UTC).timestamp() * 1000)
    a = attribute(_mail(sender="f@example.com", body=body), internal_date_ms=ms, tz=IL)
    assert (a.method, a.person_email, a.body_text) == ("inline", "dana@x.example", "טקסט מקורי")
    assert a.date_source == "gmail_internal"


def test_separator_without_sender_is_not_a_forward():
    body = "hello\n---------- Forwarded message ---------\nnothing useful here\n"
    a = attribute(_mail(body=body), tz=IL)
    assert a.method == "direct"


def test_attached_depth_limit():
    m = _msg("a0@x.example", "level 0")
    for i in range(1, 6):
        outer = _msg(f"a{i}@x.example", f"level {i}")
        outer.add_attachment(m)
        m = outer
    a = attribute(bytes(m), tz=IL)
    assert a.method == "attached"
    assert a.person_email == "a2@x.example"  # 5 levels deep, recursion stops after 3


def test_html_only_body():
    m = EmailMessage()
    m["From"] = "h@x.example"
    m["Date"] = "Thu, 17 Dec 2026 10:00:00 +0200"
    m.set_content("<p>Visible</p><div style='display:none'>hidden</div><script>x()</script>line<br>two", subtype="html")
    a = attribute(bytes(m), tz=IL)
    assert [line for line in a.body_text.split("\n") if line] == ["Visible", "line", "two"]


# ---------------------------------------------------------------- hostile input


def test_unparseable_from_is_unknown():
    a = attribute(_mail(sender="no address here"), tz=IL)
    assert a.person_email == UNKNOWN


GARBAGE = [b"", b"\x00\xff\xfe garbage", b"From: <<<@@>>>\n\n", b"Content-Type: multipart/mixed\n\nx"]


@pytest.mark.parametrize("raw", GARBAGE)
def test_garbage_never_raises(raw):
    a = attribute(raw, internal_date_ms=0, tz=IL)
    assert a.person_email == UNKNOWN


def test_parse_address_lowercases():
    assert parse_address("Yossi <Yossi@Field-HE.Example>") == ("yossi@field-he.example", "Yossi")


# ---------------------------------------------------------------- headers_text


def test_headers_text_crlf_exact(demo_dir, expected):
    for mid in expected:
        raw = (demo_dir / "eml" / f"{mid}.eml").read_bytes()
        h = attribute(raw).headers_text
        assert "\n" not in h.replace("\r\n", ""), mid
        assert not h.endswith("\r\n")
        assert h.replace("\r\n", "\n").encode() == raw.replace(b"\r\n", b"\n").split(b"\n\n", 1)[0], mid


def test_headers_text_keeps_folding_and_encoded_words():
    head = "From: a@x.example\r\nSubject: =?utf-8?b?15PXldeX?=\r\nReceived: from a\r\n by b; Thu, 17 Dec 2026"
    assert headers_text(head.encode() + b"\r\n\r\nbody") == head


# ---------------------------------------------------------------- helpers


def _msg(sender: str, body: str, date: str | None = "Thu, 17 Dec 2026 10:00:00 +0200") -> EmailMessage:
    m = EmailMessage()
    m["From"] = sender
    m["To"] = "central.inbox@example.com"
    m["Subject"] = "s"
    if date:
        m["Date"] = date
    m.set_content(body)
    return m


def _mail(sender: str = "A <a@x.example>", body: str = "text", date: str | None = "Thu, 17 Dec 2026 10:00:00 +0200",
          received: bool = True) -> bytes:
    m = _msg(sender, body, date)
    if received:
        m["Received"] = "from x by mx.google.com; Fri, 18 Dec 2026 12:00:04 +0200"
    return bytes(m)


# ---------------------------------------------------------------- review fixes


def test_forward_date_gmt_suffix_is_the_offset():
    from forensics.attribution import parse_date

    assert parse_date("December 17, 2026 at 9:15:00 AM GMT+2").isoformat() == "2026-12-17T09:15:00+02:00"
    assert parse_date("Thursday, December 17, 2026 9:15 AM UTC-05:00").utcoffset() == timedelta(hours=-5)
    assert parse_date("Thursday, December 17, 2026 9:15 AM GMT").utcoffset() == timedelta(0)


def test_zoneless_forward_date_is_operator_local_not_utc():
    # Gmail inline forward, Saturday 23:30 Israel time: must stay in the Sun 13/12 week, not jump to 20/12.
    body = ("fyi\n---------- Forwarded message ---------\nFrom: R <r@x.example>\n"
            "Date: Sat, Dec 19, 2026 at 11:30 PM\nSubject: s\n\ntext\n")
    a = attribute(_mail(sender="f@example.com", body=body), tz=IL)
    assert a.original_sent_at.isoformat() == "2026-12-19T23:30:00+02:00"
    assert a.week_start == date(2026, 12, 13)


def test_attached_original_date_beats_forward_time_when_inline_date_unparseable():
    inner = _msg("orig@x.example", "-----ההודעה המקורית-----\nמאת: דנה <dana@x.example>\nנשלח: יום ה׳\n\nטקסט",
                 date="Thu, 10 Dec 2026 10:00:00 +0200")
    outer = _msg("fwd@example.com", "see attached", date="Mon, 21 Dec 2026 10:00:00 +0200")
    outer.add_attachment(inner)
    ms = int(datetime(2026, 12, 21, 8, 0, tzinfo=UTC).timestamp() * 1000)
    a = attribute(bytes(outer), internal_date_ms=ms, tz=IL)
    assert (a.method, a.person_email, a.date_source) == ("attached", "dana@x.example", "header")
    assert a.week_start == date(2026, 12, 6)


@pytest.mark.parametrize(
    ("html", "want"),
    [
        ('<p style="display:none">tracking<p>I will hurt you tonight</p>', "I will hurt you tonight"),
        ("<ul><li hidden>x<li>shown</ul>after", "shown\nafter"),
        ("<table><tr><td style=display:none>x<td>shown</table>", "shown"),
        ("<div style=display:none><p>still hidden</p></div>vis", "vis"),
    ],
)
def test_unclosed_hidden_elements_close_like_a_browser(html, want):
    from forensics.htmltext import html_to_text

    assert html_to_text(html) == want


@pytest.mark.parametrize(
    "hidden",
    [
        "<style>.x{display:none}</style><span class=x>SECRET</span>",
        "<style>#y { visibility: hidden }</style><div id=y>SECRET</div>",
        '<span style="color:#fff;background:#fff">SECRET</span>',
        '<font color="white">SECRET</font>',
        '<span style="font-size:0.0px">SECRET</span>',
        '<div style="max-height:0;overflow:hidden">SECRET</div>',
        '<div style="position:absolute;left:-9999px">SECRET</div>',
        '<span style="opacity:0.0">SECRET</span>',
    ],
)
def test_hidden_css_tricks_dropped(hidden):
    from forensics.htmltext import html_to_text

    assert html_to_text("<p>visible</p>" + hidden) == "visible"


def test_white_text_on_dark_background_is_kept():
    from forensics.htmltext import html_to_text

    assert html_to_text('<td bgcolor="#000"><font color="white">danger</font></td>') == "danger"
    assert html_to_text('<div style="background:#123"><span style="color:#fff">danger</span></div>') == "danger"


# ---------------------------------------------------------------- hostile-input bounds (security review H1/H2)




# ---------------------------------------------------------------- AN-8: the whole visible text


def _alt(plain: str, html: str) -> EmailMessage:
    m = EmailMessage()
    m["From"] = "worker1@example.com"
    m["Subject"] = "s"
    m.set_content(plain)
    m.add_alternative(html, subtype="html")
    return m


def test_visible_text_has_the_html_alternative_when_it_differs():
    """A plain "hello" with the threat only in the HTML: the rules and the model still see the threat."""
    m = _alt("hello", "<p>hello</p><p>bomb at the gate tomorrow</p>")
    assert attribute(bytes(m)).body_text == "hello"  # disc / PER-1: innermost, plain preferred
    v = body_texts(bytes(m)).visible
    assert "hello" in v and "bomb at the gate tomorrow" in v


def test_visible_text_keeps_one_copy_of_identical_alternatives():
    m = _alt("Meeting at 10.\nSee https://x.example/a", "<p>Meeting at <b>10</b>.</p><p>See <a href='u'>here</a></p>")
    v = body_texts(bytes(m)).visible
    assert v.count("Meeting at") == 1


def test_visible_text_never_drops_a_phrase_split_across_alternatives():
    """The plain copy has every word of the HTML, but not in order: both stay, so a phrase keyword still hits."""
    m = _alt("tomorrow the gate. bomb disposal done", "<p>bomb tomorrow</p>")
    v = body_texts(bytes(m)).visible
    assert "bomb tomorrow" in v


def test_visible_text_has_every_inline_text_part():
    m = EmailMessage()
    m["From"] = "worker1@example.com"
    m.set_content("first part")
    m.add_attachment("second inline part", disposition="inline")
    m.add_attachment("a file", filename="notes.txt")
    v = body_texts(bytes(m)).visible
    assert "first part" in v and "second inline part" in v
    assert "a file" not in v  # a named file is an attachment: extract reads it (no double count)


def test_visible_text_keeps_the_note_above_a_fake_forward():
    raw = (b"From: worker1@example.com\r\nSubject: s\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n"
           b"evacuate the north gate now\r\n\r\n---------- Forwarded message ---------\r\n"
           b"From: Someone <someone@example.com>\r\nDate: Mon, 21 Dec 2026 09:00:00 +0200\r\n\r\nall quiet\r\n")
    a = attribute(raw)
    assert (a.method, a.person_email) == ("inline", "someone@example.com")  # PER-1 unchanged
    assert "evacuate" not in a.body_text  # disc text: innermost
    v = body_texts(raw).visible
    assert "evacuate the north gate now" in v and "all quiet" in v


def test_visible_text_has_the_forwarders_note_and_the_attached_original():
    inner = EmailMessage()
    inner["From"] = "worker2@example.com"
    inner.set_content("inner text")
    outer = EmailMessage()
    outer["From"] = "fwd@example.com"
    outer.set_content("note from the forwarder")
    outer.add_attachment(inner)
    v = body_texts(bytes(outer)).visible
    assert "note from the forwarder" in v and "inner text" in v


def test_body_texts_bounded_on_many_parts():
    m = EmailMessage()
    m["From"] = "a@b.example"
    m.set_content("x")
    for i in range(1500):
        m.add_attachment(f"part {i}", disposition="inline")
    bt = body_texts(bytes(m))
    assert bt.visible.count("part ") < 1000  # MAX_PARTS


# ---------------------------------------------------------------- htmltext past the stack cap (PR #12 item 5)


def test_hidden_text_past_the_stack_cap_stays_suppressed():
    from forensics.htmltext import MAX_STACK, html_texts

    deep = "<div>" * (MAX_STACK + 5)
    html = (deep + "visible deep text<div style='display:none'>secret hidden instructions here</div>"
            "<script>var evil = 1;</script>")
    visible, hidden = html_texts(html)
    assert "visible deep text" in visible
    assert "secret" not in visible and "evil" not in visible
    assert "secret hidden instructions here" in hidden  # INJ-1 still sees it


def test_text_past_the_stack_cap_without_hidden_elements_stays_visible():
    from forensics.htmltext import MAX_STACK, html_to_text

    assert "still readable" in html_to_text("<span>" * (MAX_STACK + 50) + "<b>still readable</b>")
