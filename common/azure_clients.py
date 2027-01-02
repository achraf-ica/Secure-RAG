"""Azure clients. Every client authenticates with DefaultAzureCredential (`az login`
locally, managed identity when deployed), with ONE documented exception:

Azure AI Search. The university tenant has disabled the Search service principal
(AADSTS500014), so no Entra token can be issued for it. Search therefore uses keys, which
live ONLY in Key Vault and are fetched here at runtime with DefaultAzureCredential.
This is the only file allowed to build a key credential (enforced by
tests/security/test_repo_hygiene.py). Readers get the read-only query key; only index
management and ingestion get the admin key.
"""

from __future__ import annotations

from functools import lru_cache

from azure.ai.contentsafety import ContentSafetyClient
from azure.core.credentials import AzureKeyCredential
from azure.identity import DefaultAzureCredential, get_bearer_token_provider
from azure.keyvault.secrets import SecretClient
from azure.search.documents import SearchClient
from azure.search.documents.indexes import SearchIndexClient
from openai import AzureOpenAI

from common.config import Settings, get_settings

COGNITIVE_SCOPE = "https://cognitiveservices.azure.com/.default"


def _require(value: str, name: str) -> str:
    if not value:
        raise RuntimeError(f"{name} is not set; add it to .env (see .env.example)")
    return value


@lru_cache(maxsize=1)
def credential() -> DefaultAzureCredential:
    return DefaultAzureCredential()


# The SDK defaults wait 5-10 minutes on a hung request. Bounded instead: guardrail callers
# then fail closed, and a user is not left waiting.
CONNECT_TIMEOUT_S = 10
READ_TIMEOUT_S = 60


# Clients are cached: reusing them keeps the cached Entra token and the open HTTPS
# connection. Creating one per call costs ~2 s (token fetch) + a TLS handshake each time,
# which would pollute every latency measurement.
@lru_cache(maxsize=4)
def _openai_client(endpoint: str, api_version: str) -> AzureOpenAI:
    return AzureOpenAI(
        azure_endpoint=endpoint,
        api_version=api_version,
        azure_ad_token_provider=get_bearer_token_provider(credential(), COGNITIVE_SCOPE),
        timeout=READ_TIMEOUT_S,
    )


def openai_client(settings: Settings | None = None) -> AzureOpenAI:
    s = settings or get_settings()
    return _openai_client(
        _require(s.openai_endpoint, "AZURE_OPENAI_ENDPOINT"), s.openai_api_version
    )


SEARCH_ADMIN_KV_NAME = "search-admin-key"  # noqa: S105 (Key Vault secret names)
SEARCH_QUERY_KV_NAME = "search-query-key"  # noqa: S105


@lru_cache(maxsize=2)
def _search_key(kv_secret_name: str) -> AzureKeyCredential:
    return AzureKeyCredential(key_vault_client().get_secret(kv_secret_name).value)


@lru_cache(maxsize=8)
def _search_client(endpoint: str, index: str, write: bool) -> SearchClient:
    return SearchClient(
        endpoint=endpoint,
        index_name=index,
        credential=_search_key(SEARCH_ADMIN_KV_NAME if write else SEARCH_QUERY_KV_NAME),
        connection_timeout=CONNECT_TIMEOUT_S,
        read_timeout=READ_TIMEOUT_S,
    )


def search_client(
    index: str | None = None, *, write: bool = False, settings: Settings | None = None
) -> SearchClient:
    """Read-only (query key) by default; write=True for ingestion (admin key)."""
    s = settings or get_settings()
    return _search_client(
        _require(s.search_endpoint, "SEARCH_ENDPOINT"), index or s.search_index, write
    )


def search_index_client(settings: Settings | None = None) -> SearchIndexClient:
    """Index management (create/update/delete indexes): admin key."""
    s = settings or get_settings()
    return SearchIndexClient(
        endpoint=_require(s.search_endpoint, "SEARCH_ENDPOINT"),
        credential=_search_key(SEARCH_ADMIN_KV_NAME),
    )


@lru_cache(maxsize=2)
def _content_safety_client(endpoint: str) -> ContentSafetyClient:
    return ContentSafetyClient(
        endpoint=endpoint,
        credential=credential(),
        connection_timeout=CONNECT_TIMEOUT_S,
        read_timeout=READ_TIMEOUT_S,
    )


def content_safety_client(settings: Settings | None = None) -> ContentSafetyClient:
    s = settings or get_settings()
    return _content_safety_client(_require(s.content_safety_endpoint, "CONTENT_SAFETY_ENDPOINT"))


def key_vault_client(settings: Settings | None = None) -> SecretClient:
    s = settings or get_settings()
    return SecretClient(
        vault_url=_require(s.key_vault_url, "KEY_VAULT_URL"), credential=credential()
    )
