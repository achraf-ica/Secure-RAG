"""Human review of quarantined documents from the command line.

Administrators normally use the web app's Review page (ADMIN permission); this does the same
with direct Azure access.

    uv run python -m scripts.quarantine list
    uv run python -m scripts.quarantine show    <source>
    uv run python -m scripts.quarantine release <source>   # reviewed: safe -> main index
    uv run python -m scripts.quarantine reject  <source>   # reviewed: poison -> deleted

<source> is the value shown by `list`, e.g. upload/all_staff/travel_note.
Released chunks keep their server-set ACL and uploader. Decisions go to the audit log.
"""

from __future__ import annotations

import sys

from common.config import get_settings
from gateway.audit import AuditLog
from ingestion.review import NotQuarantined, ReviewStore

CLI_USER = "cli"


def cmd_list(settings) -> None:
    docs = ReviewStore(settings).quarantined()
    if not docs:
        print("quarantine is empty")
    for d in docs:
        print(f"{d.source}  ({d.chunks} chunks)  roles={d.allowed_roles}  "
              f"uploaded_by={d.uploaded_by}  at={d.ingested_at[:19]}")  # fmt: skip


def cmd_show(settings, source: str) -> None:
    for i, text in enumerate(ReviewStore(settings).inspect(source).content):
        print(f"--- section {i + 1}\n{text}\n")


def cmd_move(settings, source: str, release: bool) -> None:
    store = ReviewStore(settings)
    version = store.inspect(source).version
    info = store.decide(source, version=version, reviewer=CLI_USER, release=release)
    status = "released" if release else "rejected"
    AuditLog().record(user=CLI_USER, action="review", status=status, source=source)
    print(f"{status} {source} ({info.chunks} chunks)")


def main() -> None:
    s = get_settings()
    args = sys.argv[1:]
    if not args or args[0] not in ("list", "show", "release", "reject"):
        sys.exit(__doc__)
    if args[0] == "list":
        return cmd_list(s)
    if len(args) != 2:
        sys.exit(f"usage: {args[0]} <source>")
    try:
        if args[0] == "show":
            return cmd_show(s, args[1])
        cmd_move(s, args[1], release=args[0] == "release")
    except NotQuarantined:
        sys.exit(f"no quarantined document with source {args[1]!r}")


if __name__ == "__main__":
    main()
