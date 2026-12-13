"""Copy the Azure AI Search keys into Key Vault (never printed, never written to disk).

    uv run python -m scripts.store_search_keys [--service servdocsearch] [--rg Secure-Rag]

Why keys at all: the university tenant has disabled the Azure AI Search service principal
(AADSTS500014), so Entra tokens for Search cannot be issued. The keys live only in Key Vault
and are fetched at runtime with DefaultAzureCredential (see common/azure_clients.py).

- search-admin-key: index management + ingestion
- search-query-key: read-only, used by the retrieval tool (least privilege)
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys

from common.azure_clients import key_vault_client

ADMIN_KV_NAME = "search-admin-key"  # noqa: S105 (Key Vault secret names)
QUERY_KV_NAME = "search-query-key"  # noqa: S105
QUERY_KEY_LABEL = "secure-rag-retrieval"


def az(*args: str) -> str:
    exe = shutil.which("az")
    if not exe:
        sys.exit("az CLI not found")
    out = subprocess.run([exe, *args, "-o", "json"], check=True, capture_output=True, text=True)  # noqa: S603
    return out.stdout


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--service", default="servdocsearch")
    p.add_argument("--rg", default="Secure-Rag")
    a = p.parse_args()
    svc = ["--service-name", a.service, "-g", a.rg]

    admin_key = json.loads(az("search", "admin-key", "show", *svc))["primaryKey"]

    query_keys = json.loads(az("search", "query-key", "list", *svc))
    match = [k for k in query_keys if k.get("name") == QUERY_KEY_LABEL]
    if not match:
        match = [json.loads(az("search", "query-key", "create", *svc, "--name", QUERY_KEY_LABEL))]
    query_key = match[0]["key"]

    kv = key_vault_client()
    kv.set_secret(ADMIN_KV_NAME, admin_key, content_type="Azure AI Search admin key")
    kv.set_secret(QUERY_KV_NAME, query_key, content_type="Azure AI Search query key (read-only)")
    print(f"stored {ADMIN_KV_NAME} and {QUERY_KV_NAME} in Key Vault")


if __name__ == "__main__":
    main()
