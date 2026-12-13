# Secure Multi-Agent RAG on Azure AI Foundry

Project rules and architecture: see [CLAUDE.md](CLAUDE.md).

## Local setup

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh   # once
uv sync                                           # creates .venv with all deps
uv run pre-commit install                         # secret scan + lint on every commit
cp .env.example .env                              # then fill in endpoints (no keys!)
az login                                          # DefaultAzureCredential uses this
```

## Tests

```bash
uv run pytest              # unit + security tests (no Azure needed); CI runs this
uv run pytest -m azure -v  # Phase 0 smoke test against live Azure
```

## Azure resources (Phase 0)

Keep everything in one resource group and put a budget alert on it.

| Resource | Tier | `.env` variable |
|---|---|---|
| Foundry project + mini chat model deployment | pay-per-token | `FOUNDRY_PROJECT_ENDPOINT`, `AZURE_OPENAI_ENDPOINT`, `CHAT_DEPLOYMENT` |
| `text-embedding-3-small` deployment | pay-per-token | `EMBEDDING_DEPLOYMENT` |
| Azure AI Search | Free | `SEARCH_ENDPOINT` |
| Content Safety | Free (F0), custom subdomain | `CONTENT_SAFETY_ENDPOINT` |
| Key Vault (RBAC permission model) | Standard | `KEY_VAULT_URL` |

Data-plane roles each teammate needs (assigned to their Entra user):

| Resource | Role |
|---|---|
| Foundry / Azure OpenAI | Cognitive Services OpenAI User (Azure AI User for agents) |
| Content Safety | Cognitive Services User |
| AI Search | Search Index Data Contributor + Search Service Contributor |
| Key Vault | Key Vault Secrets User (Secrets Officer for whoever writes test passwords) |

AI Search must have **role-based access control** enabled
(Settings → Keys → "Role-based access control" or "Both"), otherwise Entra tokens are rejected.

## Identity: local Keycloak (Phase 2)

End users sign in through Keycloak instead of Entra ID (the university tenant blocks app
registrations). Azure services are unaffected and still use `az login`.

Prerequisites: Docker Desktop with **WSL integration enabled** for this distro, and the
Key Vault Secrets Officer role (the script creates the passwords in Key Vault on first run).

```bash
uv run python -m scripts.keycloak_bootstrap up      # start, set test-user passwords, verify tokens
uv run python -m scripts.keycloak_bootstrap verify  # re-check roles/audience in tokens
uv run python -m scripts.keycloak_bootstrap down
uv run python -m scripts.keycloak_bootstrap reset   # down + wipe Keycloak's database volume
```

Admin console: http://localhost:8080 (user `admin`, password in Key Vault secret
`keycloak-admin-password`). Test users: `tech.engineer`, `hr.officer`, `ceo`.

## Layout

```
common/      config (.env + ablation flag A–E), keyless Azure client factory
infra/       Keycloak docker compose + realm file (roles, clients, test users, no passwords)
scripts/     keycloak_bootstrap.py
gateway/     FastAPI app, JWT dependency, routing, audit log
ingestion/   Prompt Shields, Sentinel agent, quarantine, indexing
query/       retrieval tool, orchestrator, critic
redteam/     attack generation agent
eval/        datasets (synthetic corpus with canaries), metrics, ablation runner
tests/       unit/, security/, smoke/ (live Azure, marker `azure`)
```
