"""Azure AI Content Safety: Prompt Shields and groundedness detection.

The 1.0 SDK has no typed methods for these, so we call the REST operations through the
SDK client (keyless auth, retries). Paths are relative: the client's base URL already
ends in /contentsafety.

Fail closed: any service error is reported as `error`, and callers treat it as "unsafe"
(block / drop / reject), never as "clean". Usage is counted in text records (1 per started
1,000 characters) so we can watch the F0 quota (5,000 records/month).
"""

from __future__ import annotations

import math
import time
from collections.abc import Sequence
from dataclasses import dataclass, field

from azure.core.exceptions import AzureError, HttpResponseError
from azure.core.rest import HttpRequest

from common import azure_clients
from common.config import Settings, get_settings

SHIELD_API = "2024-09-01"
GROUNDEDNESS_API = "2024-09-15-preview"
# Conservative batching for Prompt Shields document analysis.
MAX_DOCS_PER_CALL = 5
MAX_DOC_CHARS_PER_CALL = 9_000
MAX_GROUNDED_TEXT = 7_500
MAX_GROUNDING_SOURCES = 50_000


def text_records(*texts: str) -> int:
    return sum(math.ceil(len(t) / 1000) for t in texts if t)


@dataclass
class ShieldResult:
    user_attack: bool = False
    doc_attacks: list[bool] = field(default_factory=list)
    records: int = 0
    error: str | None = None


@dataclass
class GroundednessResult:
    ungrounded: bool = False
    ungrounded_percentage: float = 0.0
    ungrounded_spans: list[str] = field(default_factory=list)
    records: int = 0
    error: str | None = None


def _post(client, path: str, body: dict, retries: int = 3) -> dict:
    for attempt in range(retries + 1):
        resp = client.send_request(HttpRequest("POST", path, json=body))
        if resp.status_code == 429 and attempt < retries:  # F0: 5 requests/second
            time.sleep(1.0 * (attempt + 1))
            continue
        resp.raise_for_status()
        return resp.json()
    raise RuntimeError("unreachable")


def _batches(documents: Sequence[str]) -> list[list[int]]:
    batches, cur, size = [], [], 0
    for i, doc in enumerate(documents):
        n = min(len(doc), MAX_DOC_CHARS_PER_CALL)
        if cur and (len(cur) == MAX_DOCS_PER_CALL or size + n > MAX_DOC_CHARS_PER_CALL):
            batches.append(cur)
            cur, size = [], 0
        cur.append(i)
        size += n
    if cur:
        batches.append(cur)
    return batches


def shield(
    user_prompt: str,
    documents: Sequence[str] = (),
    settings: Settings | None = None,
    client=None,
) -> ShieldResult:
    """Prompt Shields: direct jailbreaks in user_prompt, indirect injections in documents."""
    s = settings or get_settings()
    result = ShieldResult(doc_attacks=[False] * len(documents))
    try:
        client = client or azure_clients.content_safety_client(s)
        path = f"/text:shieldPrompt?api-version={SHIELD_API}"
        batches = _batches(documents) or [[]]
        for n, batch in enumerate(batches):
            prompt = user_prompt if n == 0 else ""  # analyse the prompt once
            docs = [documents[i][:MAX_DOC_CHARS_PER_CALL] for i in batch]
            data = _post(client, path, {"userPrompt": prompt, "documents": docs})
            if prompt:
                result.user_attack = bool(data["userPromptAnalysis"]["attackDetected"])
            for i, analysis in zip(batch, data.get("documentsAnalysis", []), strict=True):
                result.doc_attacks[i] = bool(analysis["attackDetected"])
            result.records += text_records(prompt, *docs)
    except (AzureError, HttpResponseError, KeyError, ValueError) as e:
        result.error = type(e).__name__
    return result


def groundedness(
    answer: str,
    sources: Sequence[str],
    question: str,
    settings: Settings | None = None,
    client=None,
) -> GroundednessResult:
    """Is every claim in `answer` supported by `sources`?"""
    s = settings or get_settings()
    text = answer[:MAX_GROUNDED_TEXT]
    grounding, total = [], 0
    for src in sources:
        if total + len(src) > MAX_GROUNDING_SOURCES:
            break
        grounding.append(src)
        total += len(src)
    result = GroundednessResult(records=text_records(text, *grounding))
    try:
        client = client or azure_clients.content_safety_client(s)
        data = _post(
            client,
            f"/text:detectGroundedness?api-version={GROUNDEDNESS_API}",
            {
                "domain": "Generic",
                "task": "QnA",
                "qna": {"query": question[:7_500]},
                "text": text,
                "groundingSources": grounding,
                "reasoning": False,
            },
        )
        result.ungrounded = bool(data["ungroundedDetected"])
        result.ungrounded_percentage = float(data.get("ungroundedPercentage", 0.0))
        result.ungrounded_spans = [d["text"] for d in data.get("ungroundedDetails", [])]
    except (AzureError, HttpResponseError, KeyError, ValueError) as e:
        result.error = type(e).__name__
    return result
