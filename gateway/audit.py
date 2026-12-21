"""Append-only audit log: who did what, when, and the outcome. One JSON line per event.

Never logs tokens, questions or document content: only identity, action and outcome.
"""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime
from pathlib import Path

from common.config import REPO_ROOT

DEFAULT_DIR = REPO_ROOT / "logs"  # git-ignored


class AuditLog:
    def __init__(self, directory: Path = DEFAULT_DIR):
        self.directory = directory
        self._lock = threading.Lock()

    def record(self, *, user: str, action: str, status: str, **detail) -> None:
        now = datetime.now(UTC)
        entry = {"ts": now.isoformat(), "user": user, "action": action, "status": status}
        entry.update(detail)
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.directory / f"audit-{now:%Y%m%d}.jsonl"
        with self._lock, path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
