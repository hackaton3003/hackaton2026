"""Per-mail analysis through Ollama (PRD AN-1..5, AN-2b, PROF-3; CONTRACT §5.3).

One mail per call, no tools, schema-only output, nonce-fenced content (mail-injection-guard skill).
The reply is validated and clamped; invalid output (bad JSON, missing fields, Hebrew drift) is retried once.

Caller contract (main.py):
- returns an Analysis -> analysis_state 'analyzed';
- raises AnalysisFailed -> no valid answer after the retry (invalid output, Hebrew drift, read timeout or HTTP 5xx
  on this mail): analysis_state 'failed', so one bad mail can't stay pending forever;
- raises OllamaUnavailable -> Ollama can't be reached or rejects the request (connect error, HTTP 4xx such as a
  missing model) on the last attempt: error_code OLLAMA_DOWN, leave the mail 'pending_analysis';
- raises BudgetExhausted -> the caller's deadline left no time for an attempt: leave it 'pending_analysis' (IN-7).
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import TYPE_CHECKING

import httpx
from pydantic import BaseModel, Field

from analyze.config import AREA_NAME_MAX, NOTES_MAX, load_settings
from analyze.prompt import build_messages
from rules.match import CONFIG_DIR

if TYPE_CHECKING:
    from forensics.model import MailForAnalysis

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://ollama:11434")
TIMEOUT_S = 120.0  # SCHED-8: each Ollama call at most 120 s
CONNECT_TIMEOUT_S = 10.0  # an unreachable Ollama fails within 2 x 10 s (OLLAMA_DOWN)
MIN_ATTEMPT_S = 5.0  # don't start an attempt with less time than this left before the deadline
NUM_CTX = 8192
NUM_PREDICT = 1200  # the reply is at most ~2000 Hebrew chars; a runaway reply ends as invalid JSON
ATTEMPTS = 2  # one retry
HEBREW_MIN_RATIO = 0.6


class Analysis(BaseModel):  # also the Ollama `format` JSON schema
    summary_he: str = Field(max_length=800)
    urgency: int = Field(ge=0, le=10)
    urgency_reason_he: str = Field(max_length=300)
    threat: int = Field(ge=0, le=10)
    threat_reason_he: str = Field(max_length=300)
    distress: int = Field(ge=0, le=10)
    distress_reason_he: str = Field(max_length=300)


class OperatorContext(BaseModel):
    """Trusted operator context (PROF-3). load_operator_context() truncates to these caps before building it."""

    current_area_name: str | None = Field(default=None, max_length=AREA_NAME_MAX)
    notes_he: str | None = Field(default=None, max_length=NOTES_MAX)  # PROF-2


class AnalysisFailed(Exception):
    """The model never returned a valid analysis: store analysis_state 'failed'."""


class OllamaUnavailable(Exception):
    """Ollama could not be reached or rejected the request (OLLAMA_DOWN)."""


class BudgetExhausted(Exception):
    """No time left before the caller's deadline: leave the mail pending."""


RETRY_REMINDER = (
    "Your previous answer was invalid. Return only the JSON object of the schema, and write every text field "
    "in Hebrew only."
)


_INT_FIELDS = ("urgency", "threat", "distress")
_STR_FIELDS = {
    name: f.metadata[0].max_length for name, f in Analysis.model_fields.items() if name.endswith("_he")
}
# CJK ideographs, kana, hangul, CJK symbols/punctuation and fullwidth forms: a sign of language drift.
_CJK = re.compile(
    "[\u1100-\u11ff\u2e80-\u2fdf\u3000-\u303f\u3040-\u30ff\u3100-\u31ff\u3200-\u9fff"
    "\ua960-\ua97f\uac00-\ud7ff\uf900-\ufaff\ufe30-\ufe4f\uff00-\uffef\U00020000-\U0003ffff]"
)


def _is_hebrew(c: str) -> bool:
    return "\u0590" <= c <= "\u05ff" or "\ufb1d" <= c <= "\ufb4f"


def _drifted(s: str) -> bool:
    """True if s has any CJK, or fewer than 60% of its letters are Hebrew."""
    if _CJK.search(s):
        return True
    letters = [c for c in s if c.isalpha()]
    return bool(letters) and sum(map(_is_hebrew, letters)) / len(letters) < HEBREW_MIN_RATIO


def _score(v: object) -> int | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        n = v
    elif isinstance(v, float) and v == v and abs(v) != float("inf"):
        n = round(v)
    elif isinstance(v, str) and v.strip().lstrip("-").isdigit():
        n = int(v.strip())
    else:
        return None
    return max(0, min(10, n))


def parse_reply(raw: str) -> Analysis | None:
    """Validated, clamped Analysis from the model's raw reply, or None if it's invalid.

    Scores are clamped and strings cut to their max_length BEFORE the pydantic model is built, so an oversize
    reason or an out-of-range score never fails the mail (D100). Only a missing/wrong-typed field, an empty
    summary or Hebrew drift makes the reply invalid.
    """
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    out: dict = {}
    for name in _INT_FIELDS:
        n = _score(data.get(name))
        if n is None:
            return None
        out[name] = n
    for name, max_len in _STR_FIELDS.items():
        v = data.get(name)
        if not isinstance(v, str):
            return None
        v = v.strip()[:max_len]
        if _drifted(v):
            return None
        out[name] = v
    if not out["summary_he"]:
        return None
    return Analysis(**out)  # unknown fields dropped


def _request(model: str, messages: list[dict]) -> dict:
    req = {
        "model": model,
        "messages": messages,
        "stream": False,
        "format": Analysis.model_json_schema(),
        "options": {"temperature": 0, "num_ctx": NUM_CTX, "num_predict": NUM_PREDICT},
    }
    if model.lower().startswith("qwen3"):
        req["think"] = False
    return req


def _systemic(e: httpx.HTTPError) -> bool:
    """True if the error says Ollama itself is unusable, False if it may be specific to this mail."""
    if isinstance(e, httpx.HTTPStatusError):
        return e.response.status_code < 500
    if isinstance(e, httpx.TimeoutException):
        return isinstance(e, (httpx.ConnectTimeout, httpx.PoolTimeout))
    return True  # connect errors, protocol errors


def analyze(
    mail: MailForAnalysis,
    operator_context: OperatorContext | None,
    *,
    client: httpx.Client | None = None,
    config_dir: Path = CONFIG_DIR,
    deadline: float | None = None,
) -> Analysis:
    """Analyze one mail. No tools are ever sent. deadline is a time.monotonic() value; see the module docstring."""
    model = load_settings(config_dir).model
    own = client is None
    http = client or httpx.Client(base_url=OLLAMA_URL, timeout=TIMEOUT_S)
    systemic: Exception | None = None
    try:
        for attempt in range(ATTEMPTS):
            timeout = TIMEOUT_S
            if deadline is not None:
                timeout = min(TIMEOUT_S, deadline - time.monotonic())
                if timeout < MIN_ATTEMPT_S:
                    raise BudgetExhausted
            messages = build_messages(mail, operator_context)
            if attempt:
                messages.append({"role": "system", "content": RETRY_REMINDER})
            try:
                resp = http.post(
                    "/api/chat",
                    json=_request(model, messages),
                    timeout=httpx.Timeout(timeout, connect=min(CONNECT_TIMEOUT_S, timeout)),
                )
                resp.raise_for_status()
                content = resp.json()["message"]["content"]
            except httpx.HTTPError as e:
                systemic = e if _systemic(e) else None
                continue
            except (ValueError, KeyError, TypeError):
                systemic = None
                continue
            systemic = None
            result = parse_reply(content)
            if result is not None:
                return result
    finally:
        if own:
            http.close()
    if systemic is not None:
        raise OllamaUnavailable(type(systemic).__name__) from systemic
    raise AnalysisFailed("no valid analysis after retry")
