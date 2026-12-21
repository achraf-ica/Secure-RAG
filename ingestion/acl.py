"""Server-side document ACLs and upload permissions.

The server decides `allowed_roles` from the target collection. Clients never send ACLs,
and nothing here accepts one.
"""

from __future__ import annotations

from collections.abc import Iterable

from common.roles import DATA_ROLES, UPLOADER

COLLECTION_ACL: dict[str, tuple[str, ...]] = {
    "all_staff": ("ALL_STAFF",),
    "hr": ("HR",),
    "tech": ("TECH",),
    "executive": ("EXECUTIVE",),
}
assert all(set(roles) <= DATA_ROLES for roles in COLLECTION_ACL.values())  # noqa: S101


def allowed_roles_for(collection: str) -> list[str]:
    try:
        return list(COLLECTION_ACL[collection])
    except KeyError:
        raise ValueError(f"unknown collection {collection!r}") from None


def can_upload(user_roles: Iterable[str], collection: str) -> bool:
    """UPLOADER plus the collection's own role: HR may upload to `hr`, not to `tech`."""
    roles = set(user_roles)
    return UPLOADER in roles and bool(roles & set(allowed_roles_for(collection)))
