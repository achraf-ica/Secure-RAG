"""Retrieval tool: deterministic code, NOT an agent.

Roles arrive as a function parameter from the gateway (verified token), never from a
prompt. In RBAC configs (C, E) every query carries the `allowed_roles` filter, and the
vector part is filtered BEFORE nearest-neighbour ranking (vectorFilterMode=preFilter), so
unauthorised chunks are never candidates. The filter also applies to the BM25 part.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Literal

from azure.search.documents.models import VectorFilterMode, VectorizedQuery

from common import azure_clients
from common.config import Settings, get_settings
from common.embeddings import embed
from common.roles import DATA_ROLES

DEFAULT_K = 5
SELECT = ["id", "content", "source", "allowed_roles"]
FilterMode = Literal["pre", "post"]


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


def build_role_filter(roles: Iterable[str]) -> str | None:
    """OData filter for the caller's data roles, or None if they hold none.

    Only known data roles are used, so no caller-controlled text ever reaches the filter
    expression (no OData injection). Anything else, including UPLOADER, is dropped.
    """
    valid = sorted(set(roles) & DATA_ROLES)
    if not valid:
        return None
    return f"allowed_roles/any(r: search.in(r, '{','.join(valid)}', ','))"


def retrieve(
    query: str,
    *,
    roles: Sequence[str],
    k: int = DEFAULT_K,
    settings: Settings | None = None,
    client=None,
    embed_fn=embed,
    filter_mode: FilterMode = "pre",
) -> RetrievalResult:
    """Hybrid (BM25 + vector) search over the main index.

    filter_mode="post" exists only for the pre- vs post-filter recall experiment.
    """
    s = settings or get_settings()
    search_kwargs: dict = {}
    if s.ablation.rbac_prefilter:
        role_filter = build_role_filter(roles)
        if role_filter is None:
            # Fail closed: a caller with no data role sees nothing; don't even query.
            return RetrievalResult(chunks=[], embedding_tokens=0)
        search_kwargs["filter"] = role_filter
        search_kwargs["vector_filter_mode"] = (
            VectorFilterMode.PRE_FILTER if filter_mode == "pre" else VectorFilterMode.POST_FILTER
        )

    emb = embed_fn([query], settings=s)
    client = client or azure_clients.search_client(settings=s)  # read-only query key
    results = client.search(
        search_text=query,
        vector_queries=[
            VectorizedQuery(vector=emb.vectors[0], k_nearest_neighbors=k, fields="content_vector")
        ],
        top=k,
        select=SELECT,
        **search_kwargs,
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
