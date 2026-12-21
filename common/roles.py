"""Role vocabulary, shared by the gateway, ingestion and retrieval.

DATA_ROLES are what document ACLs (`allowed_roles`) are made of. UPLOADER is a permission,
never a data role: it can never grant read access to anything. There is no hierarchy:
no role implies another (CLAUDE.md, "App roles").
"""

from __future__ import annotations

DATA_ROLES: frozenset[str] = frozenset({"ALL_STAFF", "HR", "TECH", "EXECUTIVE"})
UPLOADER = "UPLOADER"
KNOWN_ROLES: frozenset[str] = DATA_ROLES | {UPLOADER}
