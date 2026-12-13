"""Server-side document ACLs.

The server decides `allowed_roles` from the target collection. Clients never send ACLs,
and nothing here accepts one. (Phase 2 adds the uploader-identity check at the gateway.)
"""

from __future__ import annotations

COLLECTION_ACL: dict[str, tuple[str, ...]] = {
    "all_staff": ("ALL_STAFF",),
    "hr": ("HR",),
    "tech": ("TECH",),
    "executive": ("EXECUTIVE",),
}


def allowed_roles_for(collection: str) -> list[str]:
    try:
        return list(COLLECTION_ACL[collection])
    except KeyError:
        raise ValueError(f"unknown collection {collection!r}") from None
