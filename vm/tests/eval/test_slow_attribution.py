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
