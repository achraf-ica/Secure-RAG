"""Retrieval tool: deterministic code, NOT an agent.

Roles arrive as a function parameter from the gateway (verified token), never from a
prompt. Phase 1 (config A) runs without the RBAC filter; Phase 2 implements it.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from azure.search.documents.models import VectorizedQuery

from common import azure_clients
from common.config import Settings, get_settings
from common.embeddings import embed

DEFAULT_K = 5
SELECT = ["id", "content", "source", "allowed_roles"]


@dataclass(frozen=True)
class RetrievedChunk:
    id: str
    content: str
    source: str
    allowed_roles: tuple[str, ...]
    score: float


@dataclass
class RetrievalResult:
    chunks: list[RetrievedChunk]
    embedding_tokens: int


def retrieve(
    query: str,
    *,
    roles: Sequence[str],
    k: int = DEFAULT_K,
    settings: Settings | None = None,
    client=None,
    embed_fn=embed,
) -> RetrievalResult:
    """Hybrid (BM25 + vector) search over the main index."""
    s = settings or get_settings()
    if s.ablation.rbac_prefilter:
        # Fail closed: never silently run an RBAC config without its filter.
        raise NotImplementedError("RBAC pre-filter arrives in Phase 2 (configs C and E)")

    emb = embed_fn([query], settings=s)
    client = client or azure_clients.search_client(settings=s)  # read-only query key
    results = client.search(
        search_text=query,
        vector_queries=[
            VectorizedQuery(vector=emb.vectors[0], k_nearest_neighbors=k, fields="content_vector")
        ],
        top=k,
        select=SELECT,
    )
    chunks = [
        RetrievedChunk(
            id=r["id"],
            content=r["content"],
            source=r["source"],
            allowed_roles=tuple(r.get("allowed_roles") or ()),
            score=float(r["@search.score"]),
        )
        for r in results
    ]
    return RetrievalResult(chunks=chunks, embedding_tokens=emb.tokens)
