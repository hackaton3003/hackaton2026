"""Slow prompt bound: nested fence markers plus NFKC expansion (security re-review HIGH)."""

from test_analyze_prompt import att, build_messages, make_mail, user_text


def test_nested_markers_plus_nfkc_expansion_stay_fast():
    # Was minutes: one until-stable pass per nesting level, over parts NFKC-expanded 18x (U+FDFA) after the cap.
    import time

    atts = [att(i, "a.pdf", "PDF", text="\ufdfa" * 12_000, status="read") for i in range(20)]
    mail = make_mail(body="EMAIL_" * 900 + "CONTENT" * 900, attachments=atts)
    t = time.monotonic()
    text = user_text(build_messages(mail, None))
    assert time.monotonic() - t < 2.0
    assert text.count("EMAIL_CONTENT id=") == 2  # only the real fences
