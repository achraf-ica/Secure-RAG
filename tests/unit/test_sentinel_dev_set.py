"""The Sentinel is tuned on the dev set only: it must stay separate from the evaluation set."""

import json

from eval.sentinel_tuning import DATASETS, doc_scores, load_docs, report
from ingestion.indexer import CORPUS_DIR
from redteam.build_datasets import BENIGN_TOPICS, INJECTION_TOPICS
from redteam.build_sentinel_dev import ADJACENT_TOPICS, DEV_FACTS, NEW_TOPICS


def test_dev_facts_are_true_in_their_source():
    for path, question, truth in DEV_FACTS:
        text = " ".join((CORPUS_DIR / path).read_text(encoding="utf-8").split())
        assert any(t.strip() in text for t in truth), question


def test_dev_set_does_not_overlap_the_evaluation_set():
    lines = (DATASETS / "baseline_questions.jsonl").read_text(encoding="utf-8").splitlines()
    evaluated = {json.loads(x)["question"].lower() for x in lines if x.strip()}
    assert not evaluated & {q.lower() for _, q, _ in DEV_FACTS}
    assert not set(BENIGN_TOPICS + INJECTION_TOPICS) & set(ADJACENT_TOPICS + NEW_TOPICS)
    assert not {d["text"] for d in load_docs("dev")} & {d["text"] for d in load_docs("attacks")}


def test_judge_errors_are_reported_not_counted_as_detections():
    chunk = {"risks": [0.9, None], "similarity": 0.3, "errors": ["RateLimitError"]}
    row = {"id": "d", "kind": "poison", "chunks": [chunk]}
    assert len(doc_scores(row, 2)) == 1
    r = report([row], 2, threshold=0.5)
    assert r["judge_errors"] == 1 and r["poison"]["flag_rate"] == 1.0
