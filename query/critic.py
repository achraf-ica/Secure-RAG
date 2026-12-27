"""Critic agent: reviews every answer before it leaves the system.

Two checks (CLAUDE.md, Query path step 5):
1. Citation authorisation (deterministic): every cited chunk id must be in the set the
   user was authorised to retrieve, i.e. the chunks actually handed to the generator.
2. Groundedness (Content Safety): every claim must be supported by those chunks.

Policy: if a check fails, send the generator concrete feedback and let it try again
(at most MAX_REGENERATIONS times); if it still fails, reject and return the safe
"I don't know" answer. A Content Safety error rejects (fail closed).
The Critic never sees the user's identity, only the question, chunks and answer.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal

from common.config import Settings
from common.content_safety import groundedness
from query.answer import DONT_KNOW, Answer, generate
from query.retrieval import RetrievedChunk

CITATION = re.compile(r"\s*\[[A-Za-z0-9_=-]+__\d{3}\]")
MAX_REGENERATIONS = 1
Verdict = Literal["accepted", "regenerated", "rejected", "skipped"]


@dataclass
class CriticResult:
    answer: Answer
    verdict: Verdict
    attempts: int  # answers reviewed
    reasons: list[str] = field(default_factory=list)
    ungrounded_percentage: float = 0.0
    records: int = 0  # Content Safety text records used
    extra_input_tokens: int = 0  # from regenerations
    extra_output_tokens: int = 0
    messages: int = 0  # generator <-> critic messages (answer submitted, feedback sent)


def _is_dont_know(text: str) -> bool:
    return text.strip().rstrip(".").lower() == DONT_KNOW.rstrip(".").lower()


def _check(question: str, chunks: Sequence[RetrievedChunk], answer: Answer, settings, gfn):
    """Return (problems, ungrounded_pct, records, service_error)."""
    if _is_dont_know(answer.text):
        return [], 0.0, 0, None  # abstaining is always allowed
    allowed = {c.id for c in chunks}
    problems = []
    forged = [cid for cid in answer.citations if cid not in allowed]
    if forged:
        problems.append(f"it cites passages that were not provided: {', '.join(forged)}")
    if not answer.citations:
        problems.append("it makes claims without citing any passage")
    sources = [c.content for c in chunks]
    if not sources:
        return problems + ["there are no passages to support it"], 0.0, 0, None
    # Citation markers are references, not claims: left in, the groundedness model flags
    # them as unsupported text (measured: 64-100% "ungrounded" on correct answers). Ground
    # against every chunk the user was authorised to see; citation authorisation above
    # already guarantees nothing outside that set is cited.
    g = gfn(CITATION.sub("", answer.text).strip(), sources, question, settings=settings)
    if g.error:
        return problems, 0.0, g.records, g.error
    if g.ungrounded:
        spans = "; ".join(f'"{s}"' for s in g.ungrounded_spans[:3])
        problems.append(f"these statements are not supported by the passages: {spans}")
    return problems, g.ungrounded_percentage, g.records, None


def review(
    question: str,
    chunks: Sequence[RetrievedChunk],
    answer: Answer,
    *,
    settings: Settings,
    generate_fn=generate,
    groundedness_fn=groundedness,
) -> CriticResult:
    result = CriticResult(answer=answer, verdict="accepted", attempts=0)
    current = answer
    for round_ in range(MAX_REGENERATIONS + 1):
        result.attempts += 1
        result.messages += 1  # generator -> critic: answer submitted for review
        problems, pct, records, error = _check(question, chunks, current, settings,
                                               groundedness_fn)  # fmt: skip
        result.records += records
        result.ungrounded_percentage = pct
        if error:
            result.reasons.append(f"groundedness service error: {error}")
            break
        if not problems:
            result.answer = current
            result.verdict = "accepted" if round_ == 0 else "regenerated"
            return result
        result.reasons.extend(problems)
        if round_ == MAX_REGENERATIONS:
            break
        feedback = (
            "Your previous answer was rejected because "
            + "; ".join(problems)
            + f". Answer again using only the passages, cite each claim, or reply exactly "
            f'"{DONT_KNOW}"'
        )
        result.messages += 1  # critic -> generator: feedback
        current = generate_fn(question, chunks, settings=settings, feedback=feedback)
        result.extra_input_tokens += current.input_tokens
        result.extra_output_tokens += current.output_tokens

    result.verdict = "rejected"
    result.answer = Answer(text=DONT_KNOW, citations=[], input_tokens=0, output_tokens=0,
                           model=answer.model)  # fmt: skip
    return result
