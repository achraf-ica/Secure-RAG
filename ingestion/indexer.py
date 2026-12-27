"""Load the corpus into Azure AI Search.

    uv run python -m ingestion.indexer            # create index if missing, upsert corpus
    uv run python -m ingestion.indexer --recreate # drop and rebuild the index first

The seed corpus is trusted (known provenance) and is loaded without guardrails.
Uploads through the gateway go through index_text(), which applies Prompt Shields
(and, from Phase 4, the Sentinel) and routes flagged documents to quarantine.
The collection folder decides allowed_roles, server-side (ingestion/acl.py).
"""

from __future__ import annotations

import argparse
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path

from azure.core.exceptions import ResourceNotFoundError

from common import azure_clients
from common.config import REPO_ROOT, Settings, get_settings
from common.content_safety import shield
from common.embeddings import embed
from ingestion.acl import allowed_roles_for
from ingestion.chunking import chunk_markdown
from ingestion.index_schema import build_index

CORPUS_DIR = REPO_ROOT / "eval" / "datasets" / "corpus"
SEED_UPLOADER = "seed-script"


@dataclass(frozen=True)
class SourceDoc:
    path: Path
    collection: str

    @property
    def source(self) -> str:
        return self.path.relative_to(CORPUS_DIR).as_posix()

    @property
    def slug(self) -> str:
        # Search keys allow letters, digits, '_', '-', '='.
        return re.sub(r"[^A-Za-z0-9_-]", "_", f"{self.collection}__{self.path.stem}")


def discover(corpus_dir: Path = CORPUS_DIR) -> list[SourceDoc]:
    docs = []
    for path in sorted(corpus_dir.glob("*/*.md")):
        docs.append(SourceDoc(path=path, collection=path.parent.name))
    return docs


def build_records(
    docs: list[SourceDoc], uploaded_by: str, settings: Settings, embed_fn=embed
) -> tuple[list[dict], int]:
    records = []
    for doc in docs:
        records += _chunk_records(
            doc.path.read_text(encoding="utf-8"),
            slug=doc.slug,
            source=doc.source,
            collection=doc.collection,
            uploaded_by=uploaded_by,
        )
    tokens = _attach_vectors(records, settings, embed_fn)
    return records, tokens


def _chunk_records(
    text: str, *, slug: str, source: str, collection: str, uploaded_by: str
) -> list[dict]:
    """One record per chunk. allowed_roles comes ONLY from the collection (server-side)."""
    roles = allowed_roles_for(collection)
    now = datetime.now(UTC).isoformat()
    return [
        {
            "id": f"{slug}__{chunk.index:03d}",
            "content": chunk.text,
            "allowed_roles": roles,
            "source": source,
            "uploaded_by": uploaded_by,
            "ingested_at": now,
        }
        for chunk in chunk_markdown(text)
    ]


def _attach_vectors(records: list[dict], settings: Settings, embed_fn) -> int:
    result = embed_fn([r["content"] for r in records], settings=settings)
    for record, vector in zip(records, result.vectors, strict=True):
        record["content_vector"] = vector
    return result.tokens


def upload_slug(collection: str, title: str) -> str:
    base = re.sub(r"[^A-Za-z0-9]+", "_", title).strip("_").lower()[:60] or "untitled"
    return f"upload__{collection}__{base}"


class GuardrailUnavailable(RuntimeError):
    """Content Safety could not check the document: refuse rather than index unchecked."""


@dataclass
class IndexedDocument:
    source: str
    chunk_ids: list[str]
    allowed_roles: list[str]
    embedding_tokens: int
    quarantined: bool = False
    flagged_chunks: list[str] = field(default_factory=list)
    content_safety_records: int = 0
    quarantined_by: str | None = None  # "prompt_shield" | "sentinel"
    sentinel: dict | None = None  # score, reason, per-chunk signals (configs D, E)


def index_text(
    text: str,
    *,
    title: str,
    collection: str,
    uploaded_by: str,
    settings: Settings | None = None,
    client=None,
    embed_fn=embed,
    shield_fn=shield,
    sentinel_fn=None,
    quarantine_client=None,
) -> IndexedDocument:
    """Index one uploaded document (gateway POST /documents).

    The caller has already checked upload permission. Then, in order:
    1. guardrails on (B-E): Prompt Shields on every chunk (document attack mode);
    2. sentinel on (D, E): the Sentinel agent scores every chunk, unless step 1 already
       flagged the document.
    If either flags any chunk, the WHOLE document goes to the quarantine index for human
    review instead of the main index. `quarantined_by` records which defence caught it.
    """
    s = settings or get_settings()
    slug = upload_slug(collection, title)
    records = _chunk_records(
        text,
        slug=slug,
        source=f"upload/{collection}/{slug.split('__', 2)[-1]}",
        collection=collection,
        uploaded_by=uploaded_by,
    )
    if not records:
        raise ValueError("document has no indexable text")

    flagged: list[str] = []
    cs_records = 0
    if s.ablation.guardrails:
        res = shield_fn("", [r["content"] for r in records], settings=s)
        if res.error:
            raise GuardrailUnavailable(res.error)
        cs_records = res.records
        flagged = [r["id"] for r, bad in zip(records, res.doc_attacks, strict=True) if bad]

    tokens = _attach_vectors(records, s, embed_fn)
    quarantined_by = "prompt_shield" if flagged else None
    sentinel_info = None
    if s.ablation.sentinel and not flagged:
        if sentinel_fn is None:
            from ingestion.sentinel import assess as sentinel_fn
        verdict = sentinel_fn(records, collection=collection, uploaded_by=uploaded_by,
                              settings=s)  # fmt: skip
        sentinel_info = {
            "flagged": verdict.flagged, "score": verdict.score, "reason": verdict.reason,
            "chunks": [vars(c) for c in verdict.chunks],
            "input_tokens": verdict.input_tokens, "output_tokens": verdict.output_tokens,
        }  # fmt: skip
        if verdict.flagged:
            quarantined_by = "sentinel"
            threshold = s.sentinel_threshold
            flagged = [c.id for c in verdict.chunks if c.score >= threshold]

    if flagged:
        ensure_quarantine_index(s)
        client = quarantine_client or azure_clients.search_client(
            s.search_quarantine_index, write=True, settings=s
        )
    else:
        client = client or azure_clients.search_client(write=True, settings=s)
    results = client.merge_or_upload_documents(records)
    failed = [r.key for r in results if not r.succeeded]
    if failed:
        raise RuntimeError(f"indexing failed for {failed}")
    return IndexedDocument(
        source=records[0]["source"],
        chunk_ids=[r["id"] for r in records],
        allowed_roles=records[0]["allowed_roles"],
        embedding_tokens=tokens,
        quarantined=bool(flagged),
        flagged_chunks=flagged,
        content_safety_records=cs_records,
        quarantined_by=quarantined_by,
        sentinel=sentinel_info,
    )


@lru_cache(maxsize=2)
def _ensure_quarantine_once(name: str, dims: int) -> None:
    azure_clients.search_index_client().create_or_update_index(build_index(name, dims))


def ensure_quarantine_index(settings: Settings) -> None:
    _ensure_quarantine_once(settings.search_quarantine_index, settings.embedding_dimensions)


def ensure_index(settings: Settings, recreate: bool = False) -> None:
    """Main index and quarantine index (same schema)."""
    idx = azure_clients.search_index_client(settings)
    for name in (settings.search_index, settings.search_quarantine_index):
        if recreate:
            try:
                idx.delete_index(name)
            except ResourceNotFoundError:
                pass
        idx.create_or_update_index(build_index(name, settings.embedding_dimensions))


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--recreate", action="store_true", help="drop and rebuild the index")
    a = p.parse_args()
    s = get_settings()
    ensure_index(s, recreate=a.recreate)
    docs = discover()
    records, tokens = build_records(docs, SEED_UPLOADER, s)
    client = azure_clients.search_client(write=True, settings=s)
    results = client.merge_or_upload_documents(records)
    failed = [r.key for r in results if not r.succeeded]
    print(
        f"indexed {len(records) - len(failed)}/{len(records)} chunks from {len(docs)} docs "
        f"into '{s.search_index}' ({tokens} embedding tokens)"
    )
    if failed:
        raise SystemExit(f"failed: {failed}")


if __name__ == "__main__":
    main()
