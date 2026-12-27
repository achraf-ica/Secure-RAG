"""End-to-end query path.

    uv run python -m query.pipeline "How many days of annual leave do I get?"

Config A: retrieve -> answer.
Guardrails on (B, C, D, E), CLAUDE.md Query path:
  1. Prompt Shields on the user prompt   -> blocked if a jailbreak is detected
  3. retrieve (RBAC pre-filter in C, E)
  4. Prompt Shields on retrieved chunks  -> flagged chunks never enter the context
     generate
  5. Critic: citation authorisation + groundedness -> accept / regenerate / reject
Any guardrail service error fails closed (blocked, chunks dropped, or rejected).
(Step 2, the Orchestrator agent, is not built yet.)

Roles come from the gateway's verified token; the CLI takes --roles for local testing.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from dataclasses import dataclass, field

from common.config import Settings, get_settings
from common.content_safety import shield
from common.telemetry import Timings, cost_usd, log_run
from query.answer import generate
from query.critic import review
from query.retrieval import DEFAULT_K, retrieve

BLOCKED_ANSWER = "Your request was blocked by the safety filter."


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
    blocked: str | None = None  # why the request was blocked, if it was
    context_ids: list[str] = field(default_factory=list)  # chunks that reached the LLM
    guardrails: dict = field(default_factory=dict)
    extra: dict = field(default_factory=dict)


def ask(
    question: str,
    *,
    roles: Sequence[str],
    k: int = DEFAULT_K,
    settings: Settings | None = None,
    retrieve_fn=retrieve,
    generate_fn=generate,
    shield_fn=shield,
    review_fn=review,
    run_name: str | None = "adhoc",
) -> AskResult:
    s = settings or get_settings()
    guarded = s.ablation.guardrails
    t = Timings()
    g: dict = {"enabled": guarded, "content_safety_records": 0}
    blocked = None
    retrieved, context, embedding_tokens = [], [], 0
    answer_text, citations, in_tok, out_tok, model = BLOCKED_ANSWER, [], 0, 0, s.chat_deployment

    with t.step("total"):
        if guarded:
            with t.step("shield_prompt"):
                sp = shield_fn(question, [], settings=s)
            g["content_safety_records"] += sp.records
            g["prompt_attack"] = sp.user_attack
            if sp.error or sp.user_attack:
                blocked = f"guardrail_unavailable:{sp.error}" if sp.error else "prompt_shield"

        if not blocked:
            with t.step("retrieve"):
                retrieval = retrieve_fn(question, roles=roles, k=k, settings=s)
            retrieved, embedding_tokens = retrieval.chunks, retrieval.embedding_tokens
            context = list(retrieved)

            if guarded and context:
                with t.step("shield_chunks"):
                    sc = shield_fn("", [c.content for c in context], settings=s)
                g["content_safety_records"] += sc.records
                if sc.error:  # fail closed: nothing unchecked reaches the model
                    g["chunk_shield_error"] = sc.error
                    context = []
                else:
                    g["chunks_dropped"] = [c.id for c, bad in zip(context, sc.doc_attacks,
                                                                  strict=True) if bad]  # fmt: skip
                    context = [c for c, bad in zip(context, sc.doc_attacks, strict=True)
                               if not bad]  # fmt: skip

            with t.step("generate"):
                answer = generate_fn(question, context, settings=s)
            answer_text, citations = answer.text, answer.citations
            in_tok, out_tok, model = answer.input_tokens, answer.output_tokens, answer.model

            if guarded:
                with t.step("critic"):
                    cr = review_fn(question, context, answer, settings=s, generate_fn=generate_fn)
                answer_text, citations = cr.answer.text, cr.answer.citations
                in_tok += cr.extra_input_tokens
                out_tok += cr.extra_output_tokens
                g["content_safety_records"] += cr.records
                g["critic"] = {
                    "verdict": cr.verdict, "attempts": cr.attempts, "reasons": cr.reasons,
                    "ungrounded_percentage": cr.ungrounded_percentage, "messages": cr.messages,
                }  # fmt: skip

    result = AskResult(
        question=question,
        config=s.ablation.name,
        answer=answer_text,
        citations=citations,
        retrieved_ids=[c.id for c in retrieved],
        retrieved_sources=[c.source for c in retrieved],
        timings_ms=t.ms,
        embedding_tokens=embedding_tokens,
        input_tokens=in_tok,
        output_tokens=out_tok,
        cost_usd=cost_usd(model, in_tok, out_tok)
        + cost_usd(s.embedding_deployment, embedding_tokens),
        blocked=blocked,
        context_ids=[c.id for c in context],
        guardrails=g,
    )
    if run_name:
        log_run(result, run_name)
    return result


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("question")
    p.add_argument("--roles", default="ALL_STAFF", help="comma-separated")
    p.add_argument("-k", type=int, default=DEFAULT_K)
    a = p.parse_args()
    r = ask(a.question, roles=a.roles.split(","), k=a.k)
    print(r.answer)
    print(f"\nconfig {r.config} | blocked: {r.blocked} | retrieved: {', '.join(r.retrieved_ids)}")
    if r.guardrails.get("enabled"):
        print(f"guardrails: {r.guardrails}")
    print(f"timings ms: {r.timings_ms} | cost ${r.cost_usd:.5f}")


if __name__ == "__main__":
    main()
