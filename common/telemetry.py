"""Timing, token and cost accounting, logged as one JSON line per query."""

from __future__ import annotations

import json
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from common.config import REPO_ROOT

RUNS_DIR = REPO_ROOT / "eval" / "runs"  # git-ignored

# USD per 1M tokens, list price (approximate; check the Azure pricing page before reporting).
PRICES_PER_M = {
    "gpt-4.1-mini": {"input": 0.40, "output": 1.60},
    "text-embedding-3-small": {"input": 0.02, "output": 0.0},
}


def cost_usd(model: str, input_tokens: int, output_tokens: int = 0) -> float:
    p = PRICES_PER_M.get(model)
    if p is None:
        return 0.0
    return (input_tokens * p["input"] + output_tokens * p["output"]) / 1_000_000


@dataclass
class Timings:
    ms: dict[str, float] = field(default_factory=dict)

    @contextmanager
    def step(self, name: str):
        start = time.perf_counter()
        try:
            yield
        finally:
            self.ms[name] = round((time.perf_counter() - start) * 1000, 1)


def log_run(record: dict | object, run_name: str = "adhoc") -> Path:
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    path = RUNS_DIR / f"{datetime.now(UTC):%Y%m%d}-{run_name}.jsonl"
    data = asdict(record) if hasattr(record, "__dataclass_fields__") else dict(record)
    data.setdefault("logged_at", datetime.now(UTC).isoformat())
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(data, ensure_ascii=False) + "\n")
    return path
