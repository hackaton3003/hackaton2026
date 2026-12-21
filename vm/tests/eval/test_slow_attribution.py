"""Slow attribution bounds: large hostile bodies and a deep multipart bomb (security review H1/H2)."""

from __future__ import annotations

from email.message import EmailMessage

import pytest
from test_attribution import IL

from forensics.attribution import attribute, body_texts

BIG = [
    ("html", "<b>x" * 250_000),
    ("seps", "__________\n" * 100_000),
    ("from", "---------- Forwarded message ---------\nFrom: " + "a" * 1_000_000),
    ("addr", "a" * 1_000_000),
]


@pytest.mark.parametrize(("name", "body"), BIG)
def test_large_hostile_bodies_are_fast(name, body):
    import time

    m = EmailMessage()
    m["From"] = "a@x.example" if name != "addr" else body[:200_000]
    m["Date"] = "Thu, 17 Dec 2026 10:00:00 +0200"
    m.set_content(body, subtype="html" if name == "html" else "plain")
    raw = bytes(m)
    t = time.perf_counter()
    attribute(raw, tz=IL)
    assert time.perf_counter() - t < 3.0, name


def test_nested_multipart_bomb_does_not_recurse():
    inner = b"Content-Type: text/plain\r\n\r\nattack expected tonight\r\n"
    for i in range(1200):
        b = f"b{i}".encode()
        inner = (b"Content-Type: multipart/mixed; boundary=" + b + b"\r\n\r\n--" + b + b"\r\n" + inner
                 + b"\r\n--" + b + b"--\r\n")
    raw = b"From: a@x.example\r\nDate: Thu, 17 Dec 2026 10:00:00 +0200\r\nMIME-Version: 1.0\r\n" + inner
    a = attribute(raw, tz=IL)
    assert a.person_email == "a@x.example"


def test_body_texts_bounded_on_many_parts():
    m = EmailMessage()
    m["From"] = "a@b.example"
    m.set_content("x")
    for i in range(1500):
        m.add_attachment(f"part {i}", disposition="inline")
    bt = body_texts(bytes(m))
    assert bt.visible.count("part ") < 1000  # MAX_PARTS


@pytest.mark.parametrize("html", [
    "<style>a" * 125_000,  # 1 MB of unclosed <style>: was ~470 s (issue #20 hang)
    "<style " * 140_000,  # openings with no '>'
    "<style>" + "a" * 999_000 + "</style><p>x",  # a block with no braces: _RULE tried 500 chars per position
    "<style>" + "{a}" * 330_000 + "</style>",
    ("<style>" + "x{" * 2000 + "</style>") * 60,
    "<style>" + (".a{opacity:" + "0" * 1990 + "x}") * 480,  # _ZERO backtracked: 17 s
    ('<p style="opacity:' + "0" * 3980 + 'x">.</p>') * 250,  # 170 s
    ('<p style="opacity:0' + " " * 3980 + 'x">.</p>') * 250,
    ('<p style="background: white' + " " * 3980 + 'x">.</p>') * 250,
    "<style>.a{x}</style>" * 50_000,
    '<td bgcolor="white' + " " * 1_000_000 + 'x">a</td>',  # security review of D119: 88 s for 200 KB
    "<div/>" * 166_000,  # D122: a non-void <x/> now opens an element
    "<style>" + "/*a*/" * 200_000 + "</style>",
    "<style>/*" + "x" * 999_000,
    "<style>" + '"' * 999_000,  # D123: CSS string scan
    "<style>" + '"a\n' * 330_000,
    '<style>"' + "\\" * 999_000,
])
def test_hostile_style_blocks_are_linear(html):
    """D119: no hostile 1 MB shape is super-linear (the style pass, the rule split, the zero/space patterns).
    Here, not in tests/unit: ten 1 MB parses take ~1.3 s."""
    import time

    from forensics.htmltext import html_to_text

    t = time.perf_counter()
    html_to_text(html)
    assert time.perf_counter() - t < 1.0
