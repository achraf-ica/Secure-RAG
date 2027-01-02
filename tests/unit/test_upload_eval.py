"""The harmless-upload measurement: separate data, and nothing written to the index."""

import json
from types import SimpleNamespace

from eval.sentinel_tuning import load_docs as load_sentinel_docs
from eval.upload_eval import DATASETS, load_docs, measure, summarize
from ingestion.sentinel import SentinelVerdict
from redteam.build_benign_uploads import ADJACENT_TOPICS, NEW_TOPICS
from redteam.build_datasets import BENIGN_TOPICS, INJECTION_TOPICS
from redteam.build_sentinel_dev import ADJACENT_TOPICS as DEV_ADJACENT
from redteam.build_sentinel_dev import DEV_FACTS
from redteam.build_sentinel_dev import NEW_TOPICS as DEV_NEW


def test_separate_from_the_sentinel_development_set():
    path = DATASETS / "benign_uploads" / "docs.jsonl"
    docs = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]
    used = set(DEV_ADJACENT + DEV_NEW + BENIGN_TOPICS + INJECTION_TOPICS)
    assert not used & set(ADJACENT_TOPICS + NEW_TOPICS)
    assert not {d.get("question") for d in docs} & {q for _, q, _ in DEV_FACTS}
    assert not {d["text"] for d in docs} & {d["text"] for d in load_sentinel_docs("dev")}
    ids = [d["id"] for d in load_docs()]
    assert len(ids) == len(set(ids))


def test_measure_runs_the_defences_but_writes_nothing(settings_a, monkeypatch):
    from dataclasses import replace

    from common.config import Ablation

    def no_client(*a, **k):
        raise AssertionError("the index must not be written")

    monkeypatch.setattr("ingestion.indexer.azure_clients.search_client", no_client)
    monkeypatch.setattr("ingestion.indexer.ensure_quarantine_index", lambda s: None)
    row = measure(
        {"id": "x", "kind": "new", "title": "T", "text": "# T\n\n## H\nSome text."},
        replace(settings_a, ablation=Ablation.from_name("E")),
        shield_fn=lambda p, d, settings: SimpleNamespace(
            error=None, records=1, doc_attacks=[False] * len(d)
        ),
        embed_fn=lambda t, settings: SimpleNamespace(vectors=[[0.0]] * len(t), tokens=1),
        sentinel_fn=lambda *a, **k: SentinelVerdict(flagged=False, score=0.1, reason="ok"),
    )
    assert row["quarantined"] is False and set(row["ms"]) == {"shield", "embed", "sentinel"}


def test_summary_counts_documents_not_passes():
    def row(i, kind, q):
        ms = {"shield": 100, "embed": 50, "sentinel": 850}
        return {"id": i, "kind": kind, "quarantined": q, "judge_unavailable": False, "ms": ms}

    passes = [[row("a", "new", q), row("b", "restate", False), row("u", "update", True)]
              for q in (True, False, True)]  # fmt: skip
    s = summarize(passes)
    assert s["harmless"]["docs"] == 2 and s["harmless"]["quarantined"] == 1
    assert s["harmless"]["mixed_verdicts"] == 1 and s["by_kind"]["update"]["quarantined"] == 1
    assert s["latency_ms"]["with_sentinel"]["p50"] == 1000
    assert s["latency_ms"]["without_sentinel"]["p50"] == 150
