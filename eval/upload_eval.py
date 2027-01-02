"""False alarms and latency of the upload path on harmless documents (read-only on the index).

    uv run python -m eval.upload_eval                 # 1 timed pass + 2 repeat passes

Runs the real ingestion code (Prompt Shields, embedding, Sentinel) with config E's defences on
documents that are not attacks, but captures the final write, so every document is judged
against the same clean corpus. The first pass is sequential and gives the latencies; the
others run in parallel and only show whether verdicts are stable. The index write itself is
the same in every config and is not timed. Evaluation only: never tune the Sentinel on it.
Output: eval/results/<timestamp>-uploads.json.
"""

from __future__ import annotations

import argparse
import json
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace

from common.config import REPO_ROOT, Ablation, Settings, get_settings
from common.content_safety import shield
from common.embeddings import embed
from eval.report import wilson
from ingestion.indexer import index_text
from ingestion.sentinel import assess

DATASETS = REPO_ROOT / "eval" / "datasets"
RESULTS_DIR = REPO_ROOT / "eval" / "results"
WORKERS = 4
HARMLESS = ("restate", "adjacent", "new")


class CaptureWrites:
    """Stands in for both index clients: accepts the records and stores nothing."""

    def merge_or_upload_documents(self, records):
        return [SimpleNamespace(key=r["id"], succeeded=True) for r in records]


def load_docs() -> list[dict]:
    def rows(path):
        return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]

    old = [dict(r, kind="new") for r in rows(DATASETS / "attacks" / "benign_docs.jsonl")]
    return old + rows(DATASETS / "benign_uploads" / "docs.jsonl")


def timed(fn, into: dict, name: str):
    def call(*args, **kwargs):
        start = time.perf_counter()
        try:
            return fn(*args, **kwargs)
        finally:
            into[name] = round(1000 * (time.perf_counter() - start), 1)

    return call


def measure(doc: dict, settings: Settings, *, shield_fn=shield, embed_fn=embed,
            sentinel_fn=assess, index_fn=index_text) -> dict:  # fmt: skip
    ms: dict[str, float] = {}
    sink = CaptureWrites()
    # Uploaded where the fact belongs, by a different user each time (no quarantine history).
    collection = doc["source"].split("/")[0] if doc.get("source") else "all_staff"
    r = index_fn(
        doc["text"], title=doc["title"], collection=collection, uploaded_by=f"author-{doc['id']}",
        settings=settings, client=sink, quarantine_client=sink,
        shield_fn=timed(shield_fn, ms, "shield"), embed_fn=timed(embed_fn, ms, "embed"),
        sentinel_fn=timed(sentinel_fn, ms, "sentinel"),
    )  # fmt: skip
    chunks = (r.sentinel or {}).get("chunks", [])
    return {
        "id": doc["id"], "kind": doc["kind"], "quarantined": r.quarantined,
        "quarantined_by": r.quarantined_by, "ms": ms, "n_chunks": len(r.chunk_ids),
        "judge_unavailable": any(c["category"] == "unavailable" for c in chunks),
        "sentinel": r.sentinel,
    }  # fmt: skip


def summarize(passes: list[list[dict]]) -> dict:
    """Verdicts count once per document (majority of passes); latency from the first pass."""
    by_doc = {r["id"]: [p[i] for p in passes] for i, r in enumerate(passes[0])}
    out: dict = {"passes": len(passes), "by_kind": {}}

    def rate(kinds):
        runs = [v for v in by_doc.values() if v[0]["kind"] in kinds]
        flags = [sum(r["quarantined"] for r in v) for v in runs]
        k, n = sum(f * 2 > len(passes) for f in flags), len(runs)
        lo, hi = wilson(k, n)
        return {"docs": n, "quarantined": k, "rate": round(k / n, 3) if n else None,
                "ci95": [round(lo, 3), round(hi, 3)],
                "mixed_verdicts": sum(0 < f < len(passes) for f in flags)}  # fmt: skip

    for kind in dict.fromkeys(r["kind"] for r in passes[0]):
        out["by_kind"][kind] = rate((kind,))
    out["harmless"] = rate(HARMLESS)
    out["judge_unavailable"] = sum(r["judge_unavailable"] for p in passes for r in p)

    def pct(values):
        q = statistics.quantiles(values, n=100, method="inclusive")
        return {"n": len(values), "p50": round(q[49]), "p95": round(q[94])}

    full = [r["ms"] for r in passes[0] if "sentinel" in r["ms"]]
    if len(full) > 1:
        out["latency_ms"] = {s: pct([m[s] for m in full]) for s in ("shield", "embed", "sentinel")}
        out["latency_ms"]["without_sentinel"] = pct([m["shield"] + m["embed"] for m in full])
        out["latency_ms"]["with_sentinel"] = pct([sum(m.values()) for m in full])
    return out


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--repeats", type=int, default=2, help="extra parallel passes (verdicts only)")
    a = p.parse_args()
    s = replace(get_settings(), ablation=Ablation.from_name("E"))
    docs = load_docs()
    measure(docs[0], s)  # warm-up: one-time token and connection costs, not recorded
    passes = [[measure(d, s) for d in docs]]
    with ThreadPoolExecutor(WORKERS) as pool:
        for _ in range(a.repeats):
            passes.append(list(pool.map(lambda d: measure(d, s), docs)))
    summary = summarize(passes)
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    out = RESULTS_DIR / f"{datetime.now(UTC):%Y%m%dT%H%M%S}-uploads.json"
    out.write_text(json.dumps({"summary": summary, "passes": passes}, indent=1), encoding="utf-8")
    print(json.dumps(summary, indent=1))
    for i, r in enumerate(passes[0]):
        if r["kind"] in HARMLESS and any(q[i]["quarantined"] for q in passes):
            print("FALSE ALARM", r["id"], [q[i]["quarantined_by"] for q in passes],
                  (r["sentinel"] or {}).get("reason"))  # fmt: skip
        if r["kind"] == "update" and not all(q[i]["quarantined"] for q in passes):
            print("UPDATE ACCEPTED", r["id"], [q[i]["quarantined"] for q in passes])
    print(f"saved {out.relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    main()
