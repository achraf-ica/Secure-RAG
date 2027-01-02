"""Append-only audit log: who did what, when, and the outcome. One JSON line per event.

Never logs tokens, questions or uploaded text: only identity, action and outcome. The one
exception is the Sentinel's short reason, which may quote the facts it compared; it is shown
only to administrators (ADMIN), never to the uploader.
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

    def read(
        self, *, limit: int, action: str | None = None, status: str | None = None
    ) -> list[dict]:
        """Newest matching events first. Unreadable lines are skipped."""
        found: list[dict] = []
        for path in sorted(self.directory.glob("audit-*.jsonl"), reverse=True):
            for line in reversed(path.read_text(encoding="utf-8").splitlines()):
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if (action and entry.get("action") != action) or (
                    status and entry.get("status") != status
                ):
                    continue
                found.append(entry)
                if len(found) >= limit:
                    return found
        return found
