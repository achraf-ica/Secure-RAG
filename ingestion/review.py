"""Human review of uploads: what was uploaded, what is quarantined, release or reject.

Used by the gateway's /admin routes (ADMIN permission) and by scripts/quarantine.py.
Released chunks keep their server-set ACL and uploader: review decides whether a document
is published, never who may read it.
"""

from __future__ import annotations

import hashlib
import json
import threading
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass

from azure.core.exceptions import ResourceNotFoundError

from common import azure_clients
from common.config import Settings
from common.embeddings import embed

# The vector field is not retrievable, so released chunks are re-embedded (pennies).
FIELDS = ["id", "content", "allowed_roles", "source", "uploaded_by", "ingested_at"]
METADATA = [f for f in FIELDS if f != "content"]
SEED_UPLOADER = "seed-script"


class NotQuarantined(LookupError):
    """No quarantined document has this source (or it was already decided)."""


class VersionChanged(RuntimeError):
    """The document is not the one the reviewer inspected."""


class SelfReview(PermissionError):
    """Reviewers may not decide on their own uploads."""


@dataclass(frozen=True)
class DocumentInfo:
    source: str
    uploaded_by: str
    ingested_at: str
    allowed_roles: list[str]
    chunks: int


@dataclass(frozen=True)
class QuarantinedDocument:
    info: DocumentInfo
    version: str  # fingerprint of exactly what the reviewer saw
    content: list[str]


def _version(docs: Sequence[dict]) -> str:
    canonical = json.dumps([[d[f] for f in FIELDS] for d in docs], ensure_ascii=True)
    return hashlib.sha256(canonical.encode()).hexdigest()


def _info(docs: Sequence[dict]) -> DocumentInfo:
    newest = max(docs, key=lambda d: d["ingested_at"])
    return DocumentInfo(
        source=newest["source"],
        uploaded_by=newest["uploaded_by"],
        ingested_at=newest["ingested_at"],
        allowed_roles=list(newest["allowed_roles"]),
        chunks=len(docs),
    )


def _group(docs: Sequence[dict]) -> list[DocumentInfo]:
    groups: dict[str, list[dict]] = defaultdict(list)
    for d in docs:
        groups[d["source"]].append(d)
    return sorted((_info(g) for g in groups.values()), key=lambda i: i.ingested_at, reverse=True)


def _check(results) -> None:
    failed = [r.key for r in results if not r.succeeded]
    if failed:
        raise RuntimeError(f"search index refused {failed}")


class ReviewStore:
    def __init__(self, settings: Settings, *, client_fn=None, embed_fn=embed):
        self.settings = settings
        self._client_fn = client_fn
        self._embed = embed_fn
        self._lock = threading.Lock()  # one decision at a time (one gateway process)

    def _client(self, index: str, *, write: bool = False):
        get = self._client_fn or azure_clients.search_client
        return get(index, write=write, settings=self.settings)

    def _quarantined(self, source: str | None = None, fields=FIELDS) -> list[dict]:
        flt = "source eq '{}'".format(source.replace("'", "''")) if source else None
        try:
            docs = list(
                self._client(self.settings.search_quarantine_index).search(
                    search_text="*", filter=flt, select=fields, top=1000
                )
            )
        except ResourceNotFoundError:  # nothing was ever quarantined
            return []
        return sorted(docs, key=lambda d: d["id"])

    def uploads(self) -> list[DocumentInfo]:
        """Searchable uploads, metadata only: reviewing gives no access to their content."""
        return _group(
            list(
                self._client(self.settings.search_index).search(
                    search_text="*",
                    filter=f"uploaded_by ne '{SEED_UPLOADER}'",
                    select=METADATA,
                    top=1000,
                )
            )
        )

    def quarantined(self) -> list[DocumentInfo]:
        return _group(self._quarantined(fields=METADATA))

    def inspect(self, source: str) -> QuarantinedDocument:
        docs = self._quarantined(source)
        if not docs:
            raise NotQuarantined(source)
        return QuarantinedDocument(_info(docs), _version(docs), [d["content"] for d in docs])

    def decide(self, source: str, *, version: str, reviewer: str, release: bool) -> DocumentInfo:
        """Publish or delete the document the reviewer inspected, identified by `version`.

        The version check matters: re-uploading under the same title replaces the quarantined
        chunks, so an uploader could otherwise swap the text between inspection and approval.
        """
        with self._lock:
            docs = self._quarantined(source)
            if not docs:
                raise NotQuarantined(source)
            if any(d["uploaded_by"] == reviewer for d in docs):
                raise SelfReview(source)
            if _version(docs) != version:
                raise VersionChanged(source)
            if release:
                records = [{f: d[f] for f in FIELDS} for d in docs]
                vectors = self._embed(
                    [r["content"] for r in records], settings=self.settings
                ).vectors
                for record, vector in zip(records, vectors, strict=True):
                    record["content_vector"] = vector
                main = self._client(self.settings.search_index, write=True)
                # Only leave quarantine once every chunk is safely in the main index.
                _check(main.merge_or_upload_documents(records))
            quarantine = self._client(self.settings.search_quarantine_index, write=True)
            _check(quarantine.delete_documents([{"id": d["id"]} for d in docs]))
            return _info(docs)
