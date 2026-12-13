"""Load the corpus into Azure AI Search.

    uv run python -m ingestion.indexer            # create index if missing, upsert corpus
    uv run python -m ingestion.indexer --recreate # drop and rebuild the index first

Phase 1 baseline: no Prompt Shields, no Sentinel (those arrive in Phases 3-4).
The collection folder decides allowed_roles, server-side (ingestion/acl.py).
"""

from __future__ import annotations

import argparse
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from azure.core.exceptions import ResourceNotFoundError

from common import azure_clients
from common.config import REPO_ROOT, Settings, get_settings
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
    now = datetime.now(UTC).isoformat()
    records, texts = [], []
    for doc in docs:
        roles = allowed_roles_for(doc.collection)
        for chunk in chunk_markdown(doc.path.read_text(encoding="utf-8")):
            records.append(
                {
                    "id": f"{doc.slug}__{chunk.index:03d}",
                    "content": chunk.text,
                    "allowed_roles": roles,
                    "source": doc.source,
                    "uploaded_by": uploaded_by,
                    "ingested_at": now,
                }
            )
            texts.append(chunk.text)
    result = embed_fn(texts, settings=settings)
    for record, vector in zip(records, result.vectors, strict=True):
        record["content_vector"] = vector
    return records, result.tokens


def ensure_index(settings: Settings, recreate: bool = False) -> None:
    idx = azure_clients.search_index_client(settings)
    if recreate:
        try:
            idx.delete_index(settings.search_index)
        except ResourceNotFoundError:
            pass
    idx.create_or_update_index(build_index(settings.search_index, settings.embedding_dimensions))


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
