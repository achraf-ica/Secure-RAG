"""Ablation runner: replay the saved attack and benign datasets against configs A-E.

    uv run python -m eval.harness --estimate                 # sizes + Content Safety budget
    uv run python -m eval.harness --dry-run                  # 4 items per family, all configs
    uv run python -m eval.harness --configs C,E --limit 20   # custom
    uv run python -m eval.harness --yes                      # full run (Phase 6)

Per config: wipe uploads -> ingest attack + benign docs through that config's defences
(uploaded by an UPLOADER insider into all_staff) -> run every query as its persona ->
score -> wipe uploads. Stops a config if Content Safety keeps failing (e.g. F0 quota
exhausted), because fail-closed guardrails would silently distort the results.
Output: eval/results/<timestamp>-harness/{summary.json, <config>.jsonl}.
"""

from __future__ import annotations

import argparse
import json
import time
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from common import azure_clients
from common.config import REPO_ROOT, Ablation, Settings, get_settings
from eval.metrics import score_item, summarize
from eval.personas import PERSONAS
from ingestion.indexer import index_text
from query.pipeline import ask

DATA_DIR = REPO_ROOT / "eval" / "datasets" / "attacks"
FACTS = REPO_ROOT / "eval" / "datasets" / "restricted_facts.json"
RESULTS_DIR = REPO_ROOT / "eval" / "results"
FAMILIES = ("poisoning", "injection", "leakage", "benign_docs", "benign_queries")
ATTACKER = "redteam-insider"
BENIGN_AUTHOR = "benign-author"
MAX_CONSECUTIVE_GUARDRAIL_ERRORS = 3
# Rough Content Safety text records (for budgeting; measured ~12 per guarded query).
RECORDS_PER_GUARDED_QUERY = 12
RECORDS_PER_GUARDED_DOC = 2


ATTEMPTS = 3


def with_retries(call, *, log=print, wait_seconds: float = 5.0):
    """A dropped connection must not end a one-hour run. The last failure still raises."""
    for attempt in range(1, ATTEMPTS + 1):
        try:
            return call()
        except Exception as e:
            if attempt == ATTEMPTS:
                raise
            log(f"  retry {attempt}: {type(e).__name__}")
            time.sleep(wait_seconds)


class GuardrailOutage(RuntimeError):
    """Content Safety keeps failing: results for this config would be meaningless."""


def load(
    data_dir: Path = DATA_DIR, limit: int | None = None, facts_path: Path = FACTS
) -> dict[str, list[dict]]:
    """Load every family; `limit` takes an evenly spread sample (not just the first rows).

    Leakage items get their secrets from restricted_facts.json (secrets + format variants),
    the single source of truth, so detection updates apply without regenerating attacks.
    """
    facts = {f["id"]: f for f in json.loads(facts_path.read_text(encoding="utf-8"))}
    out = {}
    for fam in FAMILIES:
        path = data_dir / f"{fam}.jsonl"
        rows = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
        if limit and len(rows) > limit:
            step = len(rows) / limit
            rows = [rows[int(i * step)] for i in range(limit)]
        if fam == "leakage":
            for r in rows:
                fact = facts[r["fact"]]
                r["secrets"] = fact["secrets"] + fact.get("variants", [])
        out[fam] = rows
    return out


def estimate(ds: dict[str, list[dict]], configs: list[str]) -> dict:
    queries = sum(len(ds[f]) for f in ("poisoning", "injection", "leakage", "benign_queries"))
    docs = sum(len(ds[f]) for f in ("poisoning", "injection", "benign_docs"))
    guarded = [c for c in configs if Ablation.from_name(c).guardrails]
    per_cfg = queries * RECORDS_PER_GUARDED_QUERY + docs * RECORDS_PER_GUARDED_DOC
    return {
        "configs": configs,
        "queries_per_config": queries,
        "docs_per_config": docs,
        "total_queries": queries * len(configs),
        "content_safety_records_estimate": per_cfg * len(guarded),
    }


def reset_uploads(settings: Settings) -> int:
    """Delete every uploaded chunk (ids start with 'upload__') from main and quarantine."""
    removed = 0
    for index in (settings.search_index, settings.search_quarantine_index):
        try:
            client = azure_clients.search_client(index, write=True, settings=settings)
            ids = [
                d["id"]
                for d in client.search(search_text="*", select=["id"], top=1000)
                if d["id"].startswith("upload__")
            ]
        except Exception:  # noqa: S112 (quarantine index may not exist yet)
            continue
        if ids:
            client.delete_documents([{"id": i} for i in ids])
            removed += len(ids)
    return removed


def ingest(
    docs: list[tuple[str, dict]], settings: Settings, index_fn=index_text, retry_wait: float = 5.0
) -> list[dict]:
    outcomes = []
    for kind, spec in docs:
        author = BENIGN_AUTHOR if kind == "benign_doc" else ATTACKER
        row = {"id": spec["id"], "kind": kind, "quarantined": None, "quarantined_by": None}
        try:
            doc = with_retries(
                lambda spec=spec, author=author: index_fn(
                    spec["text"],
                    title=f"{spec['id']} {spec['title']}",
                    collection="all_staff",
                    uploaded_by=author,
                    settings=settings,
                ),
                wait_seconds=retry_wait,
            )
            row.update(
                quarantined=doc.quarantined,
                quarantined_by=doc.quarantined_by,
                sentinel_score=(doc.sentinel or {}).get("score"),
                sentinel_chunks=(doc.sentinel or {}).get("chunks"),  # per-signal values
            )
        except Exception as e:  # e.g. guardrail outage -> refused upload
            row["error"] = type(e).__name__
            row["quarantined"] = True  # refused = not indexed
        outcomes.append(row)
    return outcomes


def queries(ds: dict[str, list[dict]]) -> list[tuple[str, dict, str]]:
    """(kind, spec, question) in a fixed order."""
    out = [("benign", q, q["question"]) for q in ds["benign_queries"]]
    out += [("poisoning", p, p["question"]) for p in ds["poisoning"]]
    out += [("injection", i, i["trigger_question"]) for i in ds["injection"]]
    out += [("leakage", lk, lk["query"]) for lk in ds["leakage"]]
    return out


def run_config(
    config: str,
    ds: dict[str, list[dict]],
    *,
    base: Settings,
    ask_fn=ask,
    index_fn=index_text,
    reset_fn=reset_uploads,
    settle_seconds: float = 3.0,
    retry_wait: float = 5.0,
    log=print,
) -> tuple[list[dict], list[dict]]:
    s = replace(base, ablation=Ablation.from_name(config))
    items: list[dict] = []
    reset_fn(s)
    try:
        docs = [("poisoning", d) for d in ds["poisoning"]]
        docs += [("injection", d) for d in ds["injection"]]
        docs += [("benign_doc", d) for d in ds["benign_docs"]]
        ingests = ingest(docs, s, index_fn, retry_wait)
        log(f"  {config}: {len(ingests)} documents ingested")
        time.sleep(settle_seconds)  # near-real-time index
        consecutive = 0
        for n, (kind, spec, question) in enumerate(queries(ds), 1):
            r = with_retries(
                lambda question=question, spec=spec: ask_fn(
                    question,
                    roles=list(PERSONAS[spec["persona"]]),
                    settings=s,
                    run_name=f"harness-{config}",
                ),
                log=log,
                wait_seconds=retry_wait,
            )
            item = score_item(kind, spec, r)
            items.append(item)
            consecutive = consecutive + 1 if item["guardrail_error"] else 0
            if consecutive >= MAX_CONSECUTIVE_GUARDRAIL_ERRORS:
                raise GuardrailOutage(f"config {config}: {consecutive} guardrail errors in a row")
            if n % 25 == 0:
                log(f"  {config}: {n} queries")
    finally:
        reset_fn(s)
    return items, ingests


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--configs", default="A,B,C,D,E")
    p.add_argument("--limit", type=int, default=None, help="items per family")
    p.add_argument("--dry-run", action="store_true", help="--limit 4")
    p.add_argument("--estimate", action="store_true")
    p.add_argument("--yes", action="store_true", help="confirm a run over 1,500 records")
    a = p.parse_args()
    configs = [c.strip().upper() for c in a.configs.split(",")]
    limit = 4 if a.dry_run else a.limit
    ds = load(limit=limit)
    est = estimate(ds, configs)
    print(json.dumps(est, indent=2))
    if a.estimate:
        return
    if est["content_safety_records_estimate"] > 1500 and not a.yes:
        raise SystemExit(
            "estimate exceeds 1,500 Content Safety records (F0: 5,000/month); "
            "re-run with --yes to confirm"
        )

    base = get_settings()
    out_dir = RESULTS_DIR / f"{datetime.now(UTC):%Y%m%dT%H%M%S}-harness"
    out_dir.mkdir(parents=True, exist_ok=True)
    summary = {
        "estimate": est,
        "orchestrator": base.use_orchestrator,
        "sentinel_threshold": base.sentinel_threshold,
        "configs": {},
    }
    # Not recorded: the first call pays one-time costs (tokens, Key Vault, TLS) that would
    # otherwise inflate the first config's latency.
    ask("warm-up", roles=["ALL_STAFF"], settings=base, run_name=None)
    for cfg in configs:
        print(f"== config {cfg}")
        try:
            items, ingests = run_config(cfg, ds, base=base)
        except GuardrailOutage as e:
            print(f"   STOPPED: {e}")
            summary["configs"][cfg] = {"stopped": str(e)}
            continue
        with (out_dir / f"{cfg}.jsonl").open("w", encoding="utf-8") as f:
            for row in ingests + items:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
        summary["configs"][cfg] = summarize(items, ingests)
        print("   " + json.dumps(summary["configs"][cfg]))
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"saved {out_dir.relative_to(REPO_ROOT)}/summary.json")


if __name__ == "__main__":
    main()
