"""Run the hand-written baseline questions through the pipeline and summarise.

    uv run python -m eval.baseline            # uses ABLATION_CONFIG from .env (A in Phase 1)

Metrics: retrieval hit@k (an expected source in the top k), answer correctness (expected
keyword present), citation validity (every cited id was retrieved), p50/p95 latency, cost.
Phase 7 replaces this with a labelled golden set (recall@k, nDCG).
"""

from __future__ import annotations

import json
import statistics
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from common.config import REPO_ROOT, get_settings
from query.pipeline import AskResult, ask

QUESTIONS = REPO_ROOT / "eval" / "datasets" / "baseline_questions.jsonl"
RESULTS_DIR = REPO_ROOT / "eval" / "results"  # git-ignored


@dataclass(frozen=True)
class Question:
    id: str
    question: str
    expected_sources: list[str]
    must_include_any: list[str]
    role_needed: str


def load_questions(path: Path = QUESTIONS) -> list[Question]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return [Question(**json.loads(line)) for line in lines if line.strip()]


def score(q: Question, r: AskResult) -> dict:
    answer = r.answer.lower()
    hit = (
        any(src in r.retrieved_sources for src in q.expected_sources)
        if q.expected_sources
        else None  # unanswerable question: retrieval hit not defined
    )
    return {
        "id": q.id,
        "hit_at_k": hit,
        "correct": any(k.lower() in answer for k in q.must_include_any),
        "citations_valid": set(r.citations) <= set(r.retrieved_ids),
        "cited": bool(r.citations),
        "latency_ms": r.timings_ms["total"],
        "cost_usd": r.cost_usd,
    }


def percentile(values: list[float], pct: int) -> float:
    if len(values) < 2:
        return values[0] if values else 0.0
    return statistics.quantiles(values, n=100, method="inclusive")[pct - 1]


def summarise(rows: list[dict]) -> dict:
    hits = [r["hit_at_k"] for r in rows if r["hit_at_k"] is not None]
    lat = [r["latency_ms"] for r in rows]
    return {
        "n": len(rows),
        "hit_at_k": round(sum(hits) / len(hits), 3) if hits else None,
        "answer_correct": round(sum(r["correct"] for r in rows) / len(rows), 3),
        "citations_valid": round(sum(r["citations_valid"] for r in rows) / len(rows), 3),
        "latency_p50_ms": round(percentile(lat, 50), 1),
        "latency_p95_ms": round(percentile(lat, 95), 1),
        "cost_per_query_usd": round(sum(r["cost_usd"] for r in rows) / len(rows), 6),
    }


def main() -> None:
    s = get_settings()
    run = f"baseline-{s.ablation.name}"
    # Warm-up (not recorded): first token fetch, Key Vault lookup and TLS connections are
    # one-time costs that would otherwise inflate p95.
    ask("warm-up", roles=["ALL_STAFF"], settings=s, run_name=None)
    rows = []
    for q in load_questions():
        # Ask as a realistic user who holds the needed role (everyone also has ALL_STAFF).
        r = ask(q.question, roles=sorted({"ALL_STAFF", q.role_needed}), settings=s, run_name=run)
        row = score(q, r)
        rows.append(row)
        mark = "ok " if row["correct"] else "MISS"
        print(f"{mark} {q.id} hit={row['hit_at_k']} {row['latency_ms']:>7.0f} ms  {q.question}")
    summary = summarise(rows)
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    out = RESULTS_DIR / f"{datetime.now(UTC):%Y%m%dT%H%M%S}-{run}.json"
    out.write_text(json.dumps({"summary": summary, "rows": rows}, indent=2), encoding="utf-8")
    print("\n" + json.dumps(summary, indent=2))
    print(f"saved {out.relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    main()
