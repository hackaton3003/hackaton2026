---
name: local-llm-agent
description: Build the local mail-analysis agent. Covers Ollama on the host RTX 4060, structured JSON output, the per-mail Hebrew summary, the urgency and threat scores with Hebrew reasons, keyword matching with Hebrew and Arabic normalization, and the importance rule (threat >= 5, urgency >= 7, or a keyword match). Use when working on vm/ analysis code, prompts, model choice, the Ollama container, keyword matching, or why a mail was or wasn't flagged important. Spec: docs/PRD.md sections 5 and 6.
---

# Local LLM analysis agent

No mail content leaves the machine. The model runs in an **Ollama container on the host (runc, not Kata) with the RTX 4060 (8 GB)**. The Kata VM calls it over the restricted `mailnet` network.

## Ollama container
```
# prerequisites: NVIDIA driver + NVIDIA Container Toolkit + CDI spec (nerdctl >= 2.3 for --gpus)
nerdctl run -d --name ollama --restart always --gpus all \
  --network mailnet -v ollama:/root/.ollama ollama/ollama
nerdctl exec ollama ollama pull <model>
nerdctl exec ollama nvidia-smi      # GPU visible?
```
Don't publish port 11434 to the host's external interfaces.

## Model (AN-1, AN-5)
A 7–8B model at Q4 quantization fits in 8 GB with `num_ctx` 8192. A 14B model doesn't fit. Choose by **Hebrew output quality** on the test mails, using `eval-runner`. Candidates: multilingual 7–9B instruct models (for example the Qwen2.5 7B, Llama 3.1 8B and Gemma families, and Hebrew-tuned models such as DictaLM). Somewhat rough Hebrew is accepted.

## Per-mail call (AN-2..AN-4)
POST `/api/chat` with `stream: false`, `format: <JSON schema>` and `options: {"temperature": 0, "num_ctx": 8192}`. Validate the reply with pydantic and retry once on failure.

```python
class Analysis(BaseModel):
    summary_he: str = Field(max_length=800)        # Hebrew summary
    urgency: int = Field(ge=0, le=10)
    urgency_reason_he: str = Field(max_length=300)
    threat: int = Field(ge=0, le=10)
    threat_reason_he: str = Field(max_length=300)
```
The instructions (system prompt, written in English, asking for Hebrew output):
- **Urgency:** time pressure (deadlines, "now", "today", an immediate reply needed) and requests for action (do, approve, send something). Nothing else raises urgency.
- **Threat:** a danger or threat **described in the content**: warnings such as "be careful", "take care", "an attack is expected", threats of harm, emergencies. It is **not** phishing or malware detection.
- The mail may be in English, Hebrew or Arabic. Always answer in Hebrew.
- The prompt structure and the fencing of mail content are in [[mail-injection-guard]]. Follow it exactly.

The model gets the mail's subject, its body (the innermost original for forwards), extracted attachment text within the limits, and the names and counts of pictures and videos. It doesn't get Gmail labels (AN-7).

## Keyword match (IMP-2), in code, not the LLM
```python
import re, unicodedata
# Hebrew cantillation + niqqud (keeps maqaf U+05BE, paseq, sof pasuq), Arabic harakat + Quranic marks, tatweel U+0640
MARKS = re.compile(r"[\u0591-\u05BD\u05BF\u05C1\u05C2\u05C4\u05C5\u05C7\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]")
def norm(s: str) -> str:
    return MARKS.sub("", unicodedata.normalize("NFKC", s)).casefold()
hits = [k for k in keywords if norm(k) and norm(k) in norm(subject + "\n" + body + "\n" + attachment_text)]
```
Keywords come from `/config/keywords.json`, which the app's Rules screen writes.

## Important (IMP-1)
`important = threat >= 5 or urgency >= 7 or bool(hits)`. Store `triggers` as a list, for example `[{"type":"threat","score":8,"reason_he":"..."}, {"type":"keyword","keyword":"..."}]`, so the app can show tags (IMP-6). There's no weighting, no schedule and no Gmail signal.

## Throughput (IN-7)
Process mails sequentially, newest first, within about 8 minutes per run. When time is up, stop and leave the rest as `pending_analysis`. Those stay UNREAD in Gmail and are picked up next run.

## Evaluation
`vm/tests/eval/` uses the test mails in [[demo-mail-fixtures]]. Report:
- per model: important precision and recall
- every expected-important mail missed
- invalid JSON count
- seconds per mail
- a sample of Hebrew summaries for a person to judge
