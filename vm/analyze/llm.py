"""Per-mail analysis through Ollama (PRD AN-1..5, AN-2b, PROF-3; CONTRACT §5.3).

One mail per call, no tools, schema-only output, nonce-fenced content (mail-injection-guard skill).
The reply is validated and clamped; invalid output (bad JSON, missing fields, Hebrew drift) is retried once.

Caller contract (main.py):
- returns an Analysis -> analysis_state 'analyzed';
- raises AnalysisFailed -> the model answered twice but never validly: analysis_state 'failed';
- raises OllamaUnavailable -> Ollama unreachable or erroring twice (error_code OLLAMA_DOWN): leave the mail
  'pending_analysis' so the next run retries it.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import TYPE_CHECKING

import httpx
from pydantic import BaseModel, Field

from analyze.config import load_settings
from analyze.prompt import build_messages
from rules.match import CONFIG_DIR

if TYPE_CHECKING:
    from forensics.model import MailForAnalysis

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://ollama:11434")
TIMEOUT_S = 120.0
NUM_CTX = 8192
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
    current_area_name: str | None = None
    notes_he: str | None = None  # ≤ 500 chars (PROF-2)


class AnalysisFailed(Exception):
    """The model never returned a valid analysis: store analysis_state 'failed'."""


class OllamaUnavailable(Exception):
    """Ollama could not be reached or returned an HTTP error (OLLAMA_DOWN)."""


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
    """Validated, clamped Analysis from the model's raw reply, or None if it's invalid."""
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
        "options": {"temperature": 0, "num_ctx": NUM_CTX},
    }
    if model.lower().startswith("qwen3"):
        req["think"] = False
    return req


def analyze(
    mail: MailForAnalysis,
    operator_context: OperatorContext | None,
    *,
    client: httpx.Client | None = None,
    config_dir: Path = CONFIG_DIR,
) -> Analysis:
    """Analyze one mail. No tools are ever sent. See the module docstring for the outcomes."""
    model = load_settings(config_dir).model
    own = client is None
    http = client or httpx.Client(base_url=OLLAMA_URL, timeout=TIMEOUT_S)
    transport_error: Exception | None = None
    try:
        for _ in range(ATTEMPTS):
            try:
                resp = http.post("/api/chat", json=_request(model, build_messages(mail, operator_context)))
                resp.raise_for_status()
                content = resp.json()["message"]["content"]
            except httpx.HTTPError as e:
                transport_error = e
                continue
            except (ValueError, KeyError, TypeError):
                transport_error = None
                continue
            transport_error = None
            result = parse_reply(content)
            if result is not None:
                return result
    finally:
        if own:
            http.close()
    if transport_error is not None:
        raise OllamaUnavailable(type(transport_error).__name__) from transport_error
    raise AnalysisFailed("no valid analysis after retry")
