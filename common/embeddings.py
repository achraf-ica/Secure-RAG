"""Batched embeddings with the configured deployment and dimensions."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from common import azure_clients
from common.config import Settings, get_settings

BATCH_SIZE = 64


@dataclass
class EmbeddingResult:
    vectors: list[list[float]]
    tokens: int


def embed(texts: Sequence[str], settings: Settings | None = None, client=None) -> EmbeddingResult:
    s = settings or get_settings()
    client = client or azure_clients.openai_client(s)
    vectors: list[list[float]] = []
    tokens = 0
    for start in range(0, len(texts), BATCH_SIZE):
        batch = list(texts[start : start + BATCH_SIZE])
        resp = client.embeddings.create(
            model=s.embedding_deployment, input=batch, dimensions=s.embedding_dimensions
        )
        vectors.extend(d.embedding for d in sorted(resp.data, key=lambda d: d.index))
        tokens += resp.usage.total_tokens
    return EmbeddingResult(vectors=vectors, tokens=tokens)
