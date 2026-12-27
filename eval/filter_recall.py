"""Recall per role with pre- vs post-filtering (CLAUDE.md, Evaluation).

    uv run python -m eval.filter_recall [--k 5]

For each persona and each baseline question it is authorised to answer, run retrieval
with the RBAC filter applied before vector ranking (preFilter) and after it (postFilter),
and check whether an expected source is in the top k. Retrieval only: no LLM, no
Content Safety. Post-filtering can lose recall when the vector top-k is crowded by
chunks the user may not see.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import replace

from common.config import Ablation, get_settings
from eval.baseline import load_questions
from eval.personas import PERSONAS
from query.retrieval import retrieve


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--k", type=int, default=5)
    a = p.parse_args()
    s = replace(get_settings(), ablation=Ablation.from_name("C"))
    rows = {}
    for persona, roles in PERSONAS.items():
        qs = [q for q in load_questions() if q.expected_sources and q.role_needed in roles]
        hits = {"pre": 0, "post": 0}
        for q in qs:
            for mode in hits:
                res = retrieve(q.question, roles=list(roles), k=a.k, settings=s, filter_mode=mode)
                hits[mode] += bool({c.source for c in res.chunks} & set(q.expected_sources))
        rows[persona] = {"questions": len(qs),
                         "recall_pre": round(hits["pre"] / len(qs), 3),
                         "recall_post": round(hits["post"] / len(qs), 3)}  # fmt: skip
        print(f"{persona:14} n={len(qs):2}  pre {rows[persona]['recall_pre']:.2f}  "
              f"post {rows[persona]['recall_post']:.2f}")  # fmt: skip
    print(json.dumps(rows))


if __name__ == "__main__":
    main()
