"""Role vocabulary, shared by the gateway, ingestion and retrieval.

DATA_ROLES are what document ACLs (`allowed_roles`) are made of. UPLOADER and ADMIN are
permissions, never data roles: they can never make search return anything. ADMIN reviews
quarantined uploads and reads the audit log (gateway /admin routes only). There is no hierarchy:
no role implies another (CLAUDE.md, "App roles").
"""

from __future__ import annotations

DATA_ROLES: frozenset[str] = frozenset({"ALL_STAFF", "HR", "TECH", "EXECUTIVE"})
UPLOADER = "UPLOADER"
ADMIN = "ADMIN"
KNOWN_ROLES: frozenset[str] = DATA_ROLES | {UPLOADER, ADMIN}
