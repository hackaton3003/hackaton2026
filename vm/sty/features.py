"""Writing-style features (PRD STY-1, docs/CONTRACT.md §5.1).

STUB created by the coordinator so track A can call it before track D lands.
Track D replaces the body of compute_style(); the signature and FEATURE_KEYS are frozen.
"""

from datetime import datetime

FEATURE_KEYS: tuple[str, ...] = (
    "char_len", "word_count", "avg_sentence_len", "newline_rate",
    "ratio_he", "ratio_ar", "ratio_en",
    "punct_rate", "exclaim_rate", "question_rate", "emoji_rate", "upper_ratio",
    "has_greeting", "has_signoff", "send_hour",
)


def compute_style(text: str, sent_at: datetime) -> dict[str, float]:
    """Pure, deterministic, no I/O, < 5 ms. text = mail.body_text. Returns exactly FEATURE_KEYS."""
    return {key: 0.0 for key in FEATURE_KEYS}
