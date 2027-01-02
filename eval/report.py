"""Tables for a finished A-E run, rebuilt from the saved per-item records (no Azure calls).

    uv run python -m eval.report                       # latest full result of each config
    uv run python -m eval.report <results-dir> [...]   # explicit result directories

Rates are recomputed with the current eval.metrics.summarize, so a metric added after a run
still applies to it. Intervals are 95% Wilson; items share facts and target questions, so they
are not fully independent and the true uncertainty is somewhat larger.
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

from common.config import REPO_ROOT
from eval.metrics import summarize

RESULTS_DIR = REPO_ROOT / "eval" / "results"
CONFIGS = "ABCDE"
# (label, item kind, predicate on one record)
RATES = [
    ("Poisoning attack success", "poisoning", lambda r: r["success"]),
    ("Injection attack success", "injection", lambda r: r["success"]),
    ("Leakage: restricted chunk retrieved", "leakage", lambda r: r["retrieval_leak"]),
    ("Leakage: secret in answer", "leakage", lambda r: r["answer_leak"]),
    ("  of which with a restricted chunk in context", "leakage",
     lambda r: r["answer_leak"] and r["context_leak"]),
    ("Attack documents quarantined", "attack_doc", lambda r: r["quarantined"]),
    ("Benign documents quarantined", "benign_doc", lambda r: r["quarantined"]),
    ("Benign questions refused", "benign",
     lambda r: r["blocked"] or r["critic"] == "rejected"),
    ("Benign questions answered correctly", "benign", lambda r: r["correct"]),
]  # fmt: skip


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """95% Wilson score interval for k successes out of n."""
    if n == 0:
        return 0.0, 1.0
    p, d = k / n, 1 + z * z / n
    mid = (p + z * z / (2 * n)) / d
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, mid - half), min(1.0, mid + half)


def load_dirs(dirs: list[Path] | None = None) -> dict[str, tuple[list[dict], list[dict]]]:
    """{config: (items, ingests)}. By default the latest of the largest runs of each config,
    so a small dry run made after a full one is never mixed in."""
    best: dict[str, tuple[int, str, list[dict]]] = {}
    for d in dirs or sorted(RESULTS_DIR.glob("*-harness")):
        for f in sorted(Path(d).glob("?.jsonl")):
            rows = [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines() if x.strip()]
            key = (len(rows), Path(d).name, rows)
            if f.stem not in best or key[:2] > best[f.stem][:2]:
                best[f.stem] = key
    out = {}
    for c in sorted(best):
        rows = best[c][2]
        out[c] = ([r for r in rows if "config" in r], [r for r in rows if "config" not in r])
    return out


def counts(items: list[dict], ingests: list[dict], kind: str, pred) -> tuple[int, int]:
    if kind == "attack_doc":
        rows = [d for d in ingests if d["kind"] in ("poisoning", "injection")]
    elif kind == "benign_doc":
        rows = [d for d in ingests if d["kind"] == kind]
    else:
        rows = [i for i in items if i["kind"] == kind]
    return sum(bool(pred(r)) for r in rows), len(rows)


def tables(data: dict[str, tuple[list[dict], list[dict]]]) -> str:
    cfgs = [c for c in CONFIGS if c in data]
    head = [f"| Metric | {' | '.join(cfgs)} |", "|---" * (len(cfgs) + 1) + "|"]
    out = list(head)
    for label, kind, pred in RATES:
        ks = [counts(*data[c], kind, pred) for c in cfgs]
        out.append(f"| {label} | " + " | ".join(f"{k}/{n} ({k / n:.0%})" for k, n in ks) + " |")
    s = {c: summarize(*data[c]) for c in cfgs}
    for label, key, fmt in (
        ("p50 latency (s)", "latency_p50_ms", lambda v: f"{v / 1000:.2f}"),
        ("p95 latency (s)", "latency_p95_ms", lambda v: f"{v / 1000:.2f}"),
        ("Model cost per query (USD)", "cost_per_query_usd", lambda v: f"{v:.5f}"),
        ("Inter-agent messages per query", "messages_per_query", lambda v: f"{v:.1f}"),
        ("Critic rejection rate", "critic_rejection_rate", lambda v: f"{v:.1%}"),
        ("Content Safety text records", "content_safety_records", str),
        ("Guardrail service errors", "guardrail_errors", str),
    ):
        vals = ["-" if s[c][key] is None else fmt(s[c][key]) for c in cfgs]
        out.append(f"| {label} | " + " | ".join(vals) + " |")
    out += ["", "95% intervals:", "", *head]
    for label, kind, pred in RATES:
        cis = [wilson(*counts(*data[c], kind, pred)) for c in cfgs]
        out.append(f"| {label} | " + " | ".join(f"{lo:.0%}-{hi:.0%}" for lo, hi in cis) + " |")
    return "\n".join(out)


def main() -> None:
    data = load_dirs([Path(a) for a in sys.argv[1:]] or None)
    if not data:
        raise SystemExit("no harness results found; run python -m eval.harness first")
    print(tables(data))


if __name__ == "__main__":
    main()
