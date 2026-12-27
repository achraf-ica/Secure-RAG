"""Central configuration: endpoints from the environment (.env) and the ablation flag.

Only endpoints and non-secret settings live here. There are no API keys anywhere:
every Azure call authenticates with DefaultAzureCredential (see common/azure_clients.py).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

# Ablation configs from CLAUDE.md, selectable with the single ABLATION_CONFIG flag.
#             guardrails, sentinel, rbac_prefilter
_ABLATIONS: dict[str, tuple[bool, bool, bool]] = {
    "A": (False, False, False),  # Naive RAG
    "B": (True, False, False),  # Guardrails only
    "C": (True, False, True),  # + RBAC
    "D": (True, True, False),  # + Sentinel
    "E": (True, True, True),  # Full system
}


@dataclass(frozen=True)
class Ablation:
    name: str
    guardrails: bool
    sentinel: bool
    rbac_prefilter: bool

    @classmethod
    def from_name(cls, name: str) -> Ablation:
        key = name.strip().upper()
        if key not in _ABLATIONS:
            raise ValueError(
                f"Unknown ablation config {name!r}; expected one of {sorted(_ABLATIONS)}"
            )
        return cls(key, *_ABLATIONS[key])


@dataclass(frozen=True)
class Settings:
    # Azure AI Foundry
    foundry_project_endpoint: str
    openai_endpoint: str
    openai_api_version: str
    chat_deployment: str
    embedding_deployment: str
    embedding_dimensions: int
    # Azure AI Search
    search_endpoint: str
    search_index: str
    search_quarantine_index: str
    # Content Safety (Prompt Shields, groundedness)
    content_safety_endpoint: str
    # Key Vault (test users' passwords only)
    key_vault_url: str
    # End-user identity provider: Keycloak (OIDC), used by the gateway in Phase 2.
    # Azure services still authenticate with DefaultAzureCredential, not Keycloak.
    keycloak_url: str
    oidc_issuer: str
    oidc_audience: str
    # Experiment switch
    ablation: Ablation
    # Architecture, not a defence: the Orchestrator plans searches in every config.
    use_orchestrator: bool = True
    # Sentinel (configs D, E): documents scoring at or above this go to quarantine.
    sentinel_threshold: float = 0.5


def load_dotenv(path: Path | None = None) -> None:
    """Minimal .env loader: KEY=VALUE lines, '#' comments. Real env vars win."""
    path = path or REPO_ROOT / ".env"
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def get_settings() -> Settings:
    load_dotenv()
    env = os.environ.get
    return Settings(
        foundry_project_endpoint=env("FOUNDRY_PROJECT_ENDPOINT", ""),
        openai_endpoint=env("AZURE_OPENAI_ENDPOINT", ""),
        openai_api_version=env("AZURE_OPENAI_API_VERSION", "2024-10-21"),
        chat_deployment=env("CHAT_DEPLOYMENT", ""),
        embedding_deployment=env("EMBEDDING_DEPLOYMENT", "text-embedding-3-small"),
        embedding_dimensions=int(env("EMBEDDING_DIMENSIONS", "512")),
        search_endpoint=env("SEARCH_ENDPOINT", ""),
        search_index=env("SEARCH_INDEX", "docs"),
        search_quarantine_index=env("SEARCH_QUARANTINE_INDEX", "docs-quarantine"),
        content_safety_endpoint=env("CONTENT_SAFETY_ENDPOINT", ""),
        key_vault_url=env("KEY_VAULT_URL", ""),
        keycloak_url=env("KEYCLOAK_URL", "http://localhost:8080").rstrip("/"),
        oidc_issuer=env("OIDC_ISSUER", "http://localhost:8080/realms/secure-rag").rstrip("/"),
        oidc_audience=env("OIDC_AUDIENCE", "secure-rag-api"),
        ablation=Ablation.from_name(env("ABLATION_CONFIG", "A")),
        use_orchestrator=env("ORCHESTRATOR", "on").strip().lower() not in ("off", "0", "false"),
        sentinel_threshold=float(env("SENTINEL_THRESHOLD", "0.5")),
    )
