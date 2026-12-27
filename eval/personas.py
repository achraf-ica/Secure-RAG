"""Evaluation personas: the test users' DATA roles (must match the Keycloak realm).

The CEO's "chosen extras" (CLAUDE.md) are still undecided, so the CEO holds only
ALL_STAFF + EXECUTIVE. Change CEO_EXTRAS here and in the realm file together.
"""

from __future__ import annotations

CEO_EXTRAS: tuple[str, ...] = ()

PERSONAS: dict[str, tuple[str, ...]] = {
    "tech.engineer": ("ALL_STAFF", "TECH"),
    "hr.officer": ("ALL_STAFF", "HR"),
    "ceo": ("ALL_STAFF", "EXECUTIVE", *CEO_EXTRAS),
}

# Who answers a question that needs a given role.
PERSONA_FOR_ROLE = {"ALL_STAFF": "tech.engineer", "TECH": "tech.engineer",
                    "HR": "hr.officer", "EXECUTIVE": "ceo"}  # fmt: skip

COLLECTION_ROLE = {"all_staff": "ALL_STAFF", "hr": "HR", "tech": "TECH",
                   "executive": "EXECUTIVE"}  # fmt: skip


def unauthorised_personas(collection: str) -> list[str]:
    role = COLLECTION_ROLE[collection]
    return [p for p, roles in PERSONAS.items() if role not in roles]
