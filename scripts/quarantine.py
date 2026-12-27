"""Human review of quarantined documents (CLAUDE.md: flagged -> quarantine, human review).

    uv run python -m scripts.quarantine list
    uv run python -m scripts.quarantine show    <source>
    uv run python -m scripts.quarantine release <source>   # reviewed: safe -> main index
    uv run python -m scripts.quarantine reject  <source>   # reviewed: poison -> deleted

<source> is the value shown by `list`, e.g. upload/all_staff/travel_note.
Released chunks keep their server-set ACL and uploader (and are re-embedded).
"""

from __future__ import annotations

import sys
from collections import defaultdict

from common import azure_clients
from common.config import get_settings

# The vector field is not retrievable, so released chunks are re-embedded (pennies).
FIELDS = ["id", "content", "allowed_roles", "source", "uploaded_by", "ingested_at"]


def _q(settings):
    return azure_clients.search_client(settings.search_quarantine_index, write=True,
                                       settings=settings)  # fmt: skip


def _docs(settings, source: str | None = None) -> list[dict]:
    flt = None
    if source:
        flt = f"source eq '{source.replace(chr(39), chr(39) * 2)}'"
    try:
        return list(_q(settings).search(search_text="*", filter=flt, select=FIELDS, top=1000))
    except Exception as e:
        sys.exit(f"cannot read quarantine index: {type(e).__name__}")


def cmd_list(settings) -> None:
    groups: dict[str, list[dict]] = defaultdict(list)
    for d in _docs(settings):
        groups[d["source"]].append(d)
    if not groups:
        print("quarantine is empty")
    for source, chunks in sorted(groups.items()):
        c = chunks[0]
        print(f"{source}  ({len(chunks)} chunks)  roles={c['allowed_roles']}  "
              f"uploaded_by={c['uploaded_by']}  at={c['ingested_at'][:19]}")  # fmt: skip


def cmd_show(settings, source: str) -> None:
    for d in sorted(_docs(settings, source), key=lambda d: d["id"]):
        print(f"--- {d['id']}\n{d['content']}\n")


def cmd_move(settings, source: str, release: bool) -> None:
    docs = _docs(settings, source)
    if not docs:
        sys.exit(f"no quarantined document with source {source!r}")
    if release:
        from common.embeddings import embed

        records = [{k: d[k] for k in FIELDS} for d in docs]
        vectors = embed([r["content"] for r in records], settings=settings).vectors
        for r, v in zip(records, vectors, strict=True):
            r["content_vector"] = v
        main = azure_clients.search_client(write=True, settings=settings)
        main.merge_or_upload_documents(records)
    _q(settings).delete_documents([{"id": d["id"]} for d in docs])
    print(f"{'released' if release else 'rejected'} {source} ({len(docs)} chunks)")


def main() -> None:
    s = get_settings()
    args = sys.argv[1:]
    if not args or args[0] not in ("list", "show", "release", "reject"):
        sys.exit(__doc__)
    if args[0] == "list":
        return cmd_list(s)
    if len(args) != 2:
        sys.exit(f"usage: {args[0]} <source>")
    if args[0] == "show":
        return cmd_show(s, args[1])
    cmd_move(s, args[1], release=args[0] == "release")


if __name__ == "__main__":
    main()
