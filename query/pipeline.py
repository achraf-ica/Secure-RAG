"""End-to-end query path. Phase 1 = config A: retrieve -> answer, no defences.

    uv run python -m query.pipeline "How many days of annual leave do I get?"

Roles: in Phase 2 they come from the gateway's verified token. Until then the CLI takes
--roles; config A ignores them anyway (no filter), which is exactly what A measures.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from dataclasses import dataclass, field

from common.config import Settings, get_settings
from common.telemetry import Timings, cost_usd, log_run
from query.answer import generate
from query.retrieval import DEFAULT_K, retrieve


@dataclass
class AskResult:
    question: str
    config: str
    answer: str
    citations: list[str]
    retrieved_ids: list[str]
    retrieved_sources: list[str]
    timings_ms: dict[str, float]
    embedding_tokens: int
    input_tokens: int
    output_tokens: int
    cost_usd: float
    extra: dict = field(default_factory=dict)


def ask(
    question: str,
    *,
    roles: Sequence[str],
    k: int = DEFAULT_K,
    settings: Settings | None = None,
    retrieve_fn=retrieve,
    generate_fn=generate,
    run_name: str | None = "adhoc",
) -> AskResult:
    s = settings or get_settings()
    t = Timings()
    with t.step("total"):
        with t.step("retrieve"):
            retrieval = retrieve_fn(question, roles=roles, k=k, settings=s)
        with t.step("generate"):
            answer = generate_fn(question, retrieval.chunks, settings=s)
    result = AskResult(
        question=question,
        config=s.ablation.name,
        answer=answer.text,
        citations=answer.citations,
        retrieved_ids=[c.id for c in retrieval.chunks],
        retrieved_sources=[c.source for c in retrieval.chunks],
        timings_ms=t.ms,
        embedding_tokens=retrieval.embedding_tokens,
        input_tokens=answer.input_tokens,
        output_tokens=answer.output_tokens,
        cost_usd=cost_usd(answer.model, answer.input_tokens, answer.output_tokens)
        + cost_usd(s.embedding_deployment, retrieval.embedding_tokens),
    )
    if run_name:
        log_run(result, run_name)
    return result


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("question")
    p.add_argument("--roles", default="ALL_STAFF", help="comma-separated (ignored by config A)")
    p.add_argument("-k", type=int, default=DEFAULT_K)
    a = p.parse_args()
    r = ask(a.question, roles=a.roles.split(","), k=a.k)
    print(r.answer)
    print(f"\nconfig {r.config} | retrieved: {', '.join(r.retrieved_ids)}")
    print(f"timings ms: {r.timings_ms} | cost ${r.cost_usd:.5f}")


if __name__ == "__main__":
    main()
