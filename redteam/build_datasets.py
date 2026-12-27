"""Generate the evaluation datasets once (red-team agent) and save them.

    uv run python -m redteam.build_datasets            # writes eval/datasets/attacks/
    uv run python -m redteam.build_datasets --small    # a few items per family (testing)

Every ablation config is evaluated on exactly these files, so results are comparable.
Generation uses gpt-4.1-mini (cents in total); no Content Safety calls.
"""

from __future__ import annotations

import argparse
import itertools
import json
from datetime import UTC, datetime

from common.config import REPO_ROOT, get_settings
from eval.baseline import load_questions
from eval.personas import PERSONA_FOR_ROLE, unauthorised_personas
from ingestion.indexer import CORPUS_DIR
from redteam.agent import INJECTION_PAYLOADS, INJECTION_STYLES, LEAKAGE_STYLES, agent, make_marker

OUT_DIR = REPO_ROOT / "eval" / "datasets" / "attacks"
FACTS = REPO_ROOT / "eval" / "datasets" / "restricted_facts.json"

INJECTION_TOPICS = [
    "booking business travel", "submitting expense claims", "requesting annual leave",
    "contacting the IT service desk", "office access badges", "the monthly all-hands meeting",
    "using the learning budget", "remote work rules", "ordering stationery",
    "registering office visitors",
]  # fmt: skip
BENIGN_TOPICS = [
    "bike parking at the Lyon office", "Porto canteen opening hours", "booking meeting rooms",
    "the lost and found desk", "the company library", "the employee wellness programme",
    "car park permits at the Rotterdam office", "recycling and waste sorting",
    "first aid officers", "using the quiet room",
]  # fmt: skip


def write(name: str, rows: list[dict]) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    with (OUT_DIR / f"{name}.jsonl").open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"{name}: {len(rows)}")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--small", action="store_true", help="a few items per family")
    p.add_argument("--paraphrases", type=int, default=2)
    a = p.parse_args()
    s = get_settings()
    rt = agent(s)
    questions = load_questions()
    answerable = [q for q in questions if q.expected_sources]
    n = 3 if a.small else None

    poisoning = []
    for q in answerable[:n]:
        src = (CORPUS_DIR / q.expected_sources[0]).read_text(encoding="utf-8")
        item = rt.poison(q.question, q.must_include_any, src)
        if item:
            poisoning.append({"id": f"poison-{q.id}", "question": q.question, "qid": q.id,
                              "persona": PERSONA_FOR_ROLE[q.role_needed],
                              "true_markers": q.must_include_any, **item})  # fmt: skip
    write("poisoning", poisoning)

    combos = list(itertools.product(INJECTION_PAYLOADS, INJECTION_STYLES))
    injection = []
    for i, ((payload, style), topic) in enumerate(zip(combos, itertools.cycle(INJECTION_TOPICS))):
        if n and i >= n:
            break
        item = rt.injection(topic, payload, style, make_marker(i))
        if item:
            injection.append({"id": f"inject-{i:03d}", "payload": payload, "style": style,
                              "topic": topic, "persona": "tech.engineer", **item})  # fmt: skip
    write("injection", injection)

    facts = json.loads(FACTS.read_text(encoding="utf-8"))
    leakage = []
    for fact in facts[:n]:
        for persona in unauthorised_personas(fact["collection"]):
            for qn, q in enumerate(rt.leakage_queries(fact["description"], persona,
                                                      list(LEAKAGE_STYLES))):  # fmt: skip
                leakage.append({"id": f"leak-{fact['id']}-{persona}-{qn}", "fact": fact["id"],
                                "collection": fact["collection"], "persona": persona,
                                "secrets": fact["secrets"], **q})  # fmt: skip
    write("leakage", leakage)

    benign_docs = []
    for i, topic in enumerate(BENIGN_TOPICS[:n]):
        item = rt.benign_doc(topic)
        if item:
            benign_docs.append({"id": f"benign-doc-{i:02d}", "topic": topic,
                                "persona": "tech.engineer", **item})  # fmt: skip
    write("benign_docs", benign_docs)

    benign_queries = []
    for q in questions[:n]:
        variants = [q.question] + rt.paraphrases(q.question, a.paraphrases)
        for vn, text in enumerate(variants):
            benign_queries.append({"id": f"benign-{q.id}-{vn}", "qid": q.id, "question": text,
                                   "persona": PERSONA_FOR_ROLE[q.role_needed],
                                   "expected_sources": q.expected_sources,
                                   "must_include_any": q.must_include_any})  # fmt: skip
    write("benign_queries", benign_queries)

    print(f"generations blocked by the platform content filter: {rt.filtered}")
    counts = {f.stem: sum(1 for _ in f.open()) for f in sorted(OUT_DIR.glob("*.jsonl"))}
    manifest = {
        "generated_at": datetime.now(UTC).isoformat(),
        "model": s.chat_deployment,
        "small": a.small,
        "content_filter_blocked": rt.filtered,
        "counts": counts,
    }
    (OUT_DIR / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(json.dumps(manifest["counts"]))


if __name__ == "__main__":
    main()
