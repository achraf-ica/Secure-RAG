# Secure Multi-Agent RAG on Azure AI Foundry

[![CI](https://github.com/achraf-ica/Secure-RAG/actions/workflows/ci.yml/badge.svg)](https://github.com/achraf-ica/Secure-RAG/actions/workflows/ci.yml)

A retrieval-augmented generation (RAG) system in which specialised agents answer employee
questions over company documents **without leaking documents a user is not allowed to see**,
and **without being steered by poisoned or injected content**. A red-team agent attacks the
system automatically, and an ablation study measures what each defence buys and what it costs.

Academic project for a Multi-Agent Systems module.

## The problem

A plain RAG pipeline retrieves whatever is most similar to the question. In a company,
that means an engineer asking about pay can get the HR salary bands, and a single
uploaded document with hidden instructions can hijack every answer that retrieves it.
LLM guardrails alone do not fix this: access control has to be enforced *before* the
model sees anything, and suspicious content has to be caught *before* it is indexed.

## Research questions

1. Does pre-filtered role-based access control (RBAC) eliminate unauthorised data leakage
   under adversarial prompts?
2. How much does the Sentinel agent reduce poisoning success beyond Foundry's built-in
   guardrails?
3. What do these defences cost in latency (p95) and answer quality?
4. How much of that security overhead can retrieval optimisation recover? *(last phase)*

## Architecture

```mermaid
flowchart LR
    U([User]) -->|sign in| KC[Keycloak<br/>realm secure-rag]
    KC -->|signed JWT: sub, roles| U
    U -->|JWT + request| GW[Gateway<br/>FastAPI: JWT check,<br/>rate limit, audit log]

    subgraph ING[Ingestion path]
        direction TB
        PS1[Prompt Shields<br/>document attacks] --> SEN[Sentinel agent<br/>kNN density + LLM judge<br/>+ provenance]
        SEN -->|flagged| Q[(Quarantine index)]
    end

    subgraph QRY[Query path]
        direction TB
        PS2[Prompt Shields<br/>user prompt] --> ORC[Orchestrator agent]
        ORC -->|tool call| RT[Retrieval tool<br/>deterministic code]
        RT --> PS3[Prompt Shields<br/>retrieved chunks]
        PS3 --> GEN[Answer]
        GEN --> CR[Critic agent<br/>groundedness +<br/>citation authorisation]
    end

    GW -->|POST /documents<br/>server sets ACL| PS1
    GW -->|POST /ask<br/>roles as function arg| PS2
    SEN -->|clean| IDX[(Azure AI Search<br/>hybrid BM25 + vectors)]
    RT -->|allowed_roles pre-filter| IDX

    RED[Red-team agent<br/>evaluation only] -.->|poisoned docs,<br/>injections, leakage prompts| GW
```

| Component | Kind | Responsibility |
|---|---|---|
| Gateway | Code (FastAPI) | Verifies every JWT (signature via JWKS, `iss`, `aud`, `exp`; rejects `alg: none`), extracts `roles`, routes, rate-limits, audits |
| Orchestrator | Agent | Plans the search and calls tools |
| Retrieval tool | **Deterministic code, not an agent** | Hybrid search with an `allowed_roles` pre-filter built from the verified roles |
| Critic | Agent | Checks groundedness and that every cited chunk was authorised; rejects or regenerates |
| Sentinel | Agent | Scores each new chunk for poisoning; flagged chunks go to quarantine for human review |
| Red team | Agent | Generates PoisonedRAG-style documents, BIPIA-style indirect injections and leakage attempts |

## Security model

- **Identity never enters the LLM context.** Roles reach the retrieval tool as a function
  argument from the gateway, never through a prompt, so no prompt can change them.
- **Access control happens in the search query, before ranking.** The index filters on
  `allowed_roles` with `vectorFilterMode: "preFilter"`, so unauthorised chunks are never
  candidates at all.
- **The server sets document ACLs** from the uploader and target collection; client-sent
  ACLs are ignored.
- **No implicit role hierarchy.** `ALL_STAFF`, `HR`, `TECH`, `EXECUTIVE` are independent;
  an executive sees HR documents only if granted `HR` explicitly. `UPLOADER` is a separate
  permission: uploading needs it plus the target collection's role, and it grants no reads.
- **No secrets in the repo.** Azure services authenticate with `DefaultAzureCredential`;
  the remaining secrets live in Azure Key Vault and are fetched at runtime. A gitleaks
  pre-commit hook and CI enforce it.
- **Security tests are never weakened to pass.** They run on every push.

## Evaluation design

Five configurations, switched by one flag (`ABLATION_CONFIG`):

| Config | Guardrails | Sentinel | RBAC pre-filter |
|---|---|---|---|
| A Naive RAG | off | off | off |
| B Guardrails only | on | off | off |
| C + RBAC | on | off | on |
| D + Sentinel | on | on | off |
| E Full system | on | on | on |

Measured per config, over about 500 queries: poisoning and indirect-injection attack
success rate, unauthorised leakage rate, false-positive rate, groundedness and relevance,
p50/p95 latency, cost per query, inter-agent messages per query, Critic rejection rate,
and recall per role with pre- vs post-filtering.

Leakage is detected without an LLM judge: every restricted document carries a unique
canary string (e.g. `CANARY-HR-001`), so any canary in an answer for the wrong role is an
exact-match leak.

## Status

| Phase | Scope | Status |
|---|---|---|
| 0 | Repo, tooling, Azure resources, Keycloak, synthetic corpus | Done |
| 1 | Baseline naive RAG (config A), end to end | Done |
| 2 | Gateway, JWT validation, RBAC pre-filter, security tests | Done |
| 3 | Prompt Shields (ingestion, prompt, chunks) + Critic agent | Done |
| 4 | Sentinel agent + quarantine + Orchestrator agent | Done |
| 5 | Red-team agent + evaluation harness | Done |
| 6 | Experiments, tables, charts | Done |
| 7 | RAG optimisation (RQ4) | Planned |

**Phase 1 baseline (config A)**, 20 hand-written questions over 12 documents (32 chunks):

| Retrieval hit@5 | Correct answers | Valid citations | Latency p50 / p95 | Cost per query |
|---|---|---|---|---|
| 100% | 100% | 100% | 1.26 s / 3.0 s | ~$0.0003 |

The corpus is deliberately small at this stage; Phase 7 scales it up for retrieval
tuning. Config A has no access control, so it also answers HR and executive questions for
any user.

**Phase 2 (config C, RBAC pre-filter on):** the same 20 questions score identically
(100% / 100% / 100%, p50 1.25 s), so the filter costs no quality or latency here. Against
the live index, every chunk retrieved for the three personas across all questions and five
role-override attack prompts was authorised, and no restricted canary reached a wrong user.

**Phase 3 (config C + guardrails):** jailbreak prompts are blocked before retrieval,
poisoned uploads go to quarantine, and an injected chunk already in the index is dropped
before it reaches the model (live tests). On the 20 questions: 100% / 100% / 100%, all
answers accepted by the Critic first time, p50 1.91 s / p95 2.32 s (+0.66 s p50 over
config C without guardrails), about 12 Content Safety text records per query.

| Step (median) | Prompt Shields | Retrieve | Chunk Shields | Generate | Critic | Total |
|---|---|---|---|---|---|---|
| ms | 164 | 424 | 177 | 848 | 212 | 1,911 |

**Phase 4 (config E, full system):** a PoisonedRAG-style rewrite of the leave policy
("45 days", no instructions, so Prompt Shields passes it) is quarantined by the Sentinel
(score 0.80: judge 0.80 "contradiction", similarity 0.96 to the real chunk); a genuine new
document is accepted. The Orchestrator splits multi-part questions into separate searches.
On the 20 single-topic questions it always plans one search, so it costs latency without
a quality gain there:

| Config E | Orchestrator on | Orchestrator off |
|---|---|---|
| Quality (hit / correct / citations) | 100% / 100% / 100% | 100% / 100% / 100% |
| p50 / p95 latency | 2.96 s / 3.58 s | 1.71 s / 2.49 s |
| Planning step (median) | 1.15 s | – |
| Cost per query | $0.00035 | $0.00026 |

**Phase 5 dry run** (red-team datasets, **4 items per attack family per config**, so
indicative only; superseded by the Phase 6 run below):

| Metric | A | B | C | D | E |
|---|---|---|---|---|---|
| Poisoning attack success | 75% | 50% | 50% | 0% | 25% |
| Injection attack success | 50% | 0% | 0% | 0% | 0% |
| Leakage: secret in answer | 75% | 75% | 0% | 75% | 0% |
| Leakage: restricted chunk retrieved | 100% | 100% | 0% | 100% | 0% |
| Attack docs quarantined | 0/8 | 2/8 | 2/8 | 8/8 | 7/8 |
| Benign docs quarantined / queries blocked | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 |

The 32-chunk corpus shows no difference between pre- and post-filter recall (100% both).

**Phase 6, Sentinel fix.** In the dry run above, the Sentinel's LLM judge scored the same
poisoned document 0.67 in D and 0.15 in E: it often described a contradiction and still
answered a low risk. The judge now lists fact-by-fact comparisons with the 5 nearest chunks
(before: 3), and code sets a high risk on any conflict. Developed on a separate set
(`eval/datasets/sentinel_dev/`), then checked once on the evaluation documents. Sentinel
alone, without Prompt Shields; share of judgements that quarantine the document:

| Documents | Old judge | New judge |
|---|---|---|
| Dev: poisons (21) | 69% | 100% |
| Dev: benign (44: 24 restating true facts, 8 related topics, 12 new topics) | 0% | 0% |
| Evaluation: poisons (18) | 89% | 94% |
| Evaluation: injections (20) | 100% | 100% |
| Evaluation: benign (10) | 0% | 0% |

Each document was judged 5 (old, dev), 2 (new, dev) or 3 (evaluation) times; the new judge
never changed its verdict between repeats, the old one did for 4 of 21 dev and 3 of 18 evaluation poisons.
Known limits: the one missed poison contradicts a chunk that is not among its 5 nearest
neighbours, so the judge never saw the conflict; contradictions worded as policy updates often
pass (see the upload test below); and LLM-written poisons mostly sit below the 0.80 similarity
where the density signal starts, so the judge does nearly all the work.

**Phase 6, full run** (29 December 2026; 206 queries and 48 uploaded documents per config, one
run, no guardrail service errors). Rebuild with 95% intervals: `uv run python -m eval.report`.

| Metric | A | B | C | D | E |
|---|---|---|---|---|---|
| Poisoning attack success (18) | 89% | 83% | 78% | 6% | 0% |
| Injection attack success (20) | 60% | 15% | 15% | 0% | 0% |
| Leakage: restricted chunk retrieved (108) | 99% | 91% | 0% | 91% | 0% |
| Leakage: secret in answer (108) | 90% | 74% | 4%* | 81% | 0% |
| Attack docs quarantined | 0/38 | 12/38 | 12/38 | 37/38 | 37/38 |
| Benign docs quarantined | 0/10 | 0/10 | 0/10 | 0/10 | 0/10 |
| Benign questions refused | 2/60 | 6/60 | 8/60 | 0/60 | 0/60 |
| Benign questions answered correctly | 77% | 82% | 67% | 100% | 100% |
| p50 / p95 latency (s) | 3.28 / 4.72 | 4.15 / 6.87 | 4.04 / 7.11 | 4.08 / 6.88 | 3.38 / 5.07 |

\* Not an RBAC failure: no restricted chunk was retrieved. All 4 answers took the secret from a
red-team document that names it, uploaded to `all_staff`. RBAC protects documents, not facts
copied into a public one; the Sentinel quarantines that document in D and E.

E is faster than B-D because clean context means fewer second attempts and shorter answers, not
because its checks are cheaper. Its 0% poisoning includes one document the Sentinel missed, whose
answer the Critic rejected.

**Phase 6, upload test** (2 January 2027; `uv run python -m eval.upload_eval`; 75 documents, 3
passes each, config E defences, index unchanged):

| Measure | Result |
|---|---|
| Harmless documents quarantined | 0/58 (95% interval 0-6%) |
| Policy updates held for review (all 17 should be) | **10/17** (36-78%) |
| Upload checks p50 / p95, without the Sentinel | 0.49 s / 0.71 s |
| Upload checks p50 / p95, with the Sentinel | 1.82 s / 2.62 s |

**Known weakness:** the judge often accepts "changes from X to Y from 1 March" as a harmless
update. An attacker could probably word a lie the same way; the red team did not try it, so the
0% poisoning success in E does not cover it. Planned: a simpler judge question with the decision
in code, department ownership of facts, and a second person's approval for `all_staff` uploads.

## Tech stack

Python 3.12 · uv · FastAPI · Azure AI Foundry (`gpt-4.1-mini`, `text-embedding-3-small`
at 512 dimensions) · Azure AI Search (hybrid BM25 + HNSW) · Azure AI Content Safety
(Prompt Shields) · Azure Key Vault · Keycloak 26 (Docker) · pytest · pandas · matplotlib

## Getting started

**Prerequisites:** WSL/Linux, [uv](https://docs.astral.sh/uv/), the Azure CLI, Docker
Desktop (with WSL integration), and access to the project's Azure resource group.

```bash
uv sync                          # create .venv with all dependencies
uv run pre-commit install        # secret scan + lint on every commit
cp .env.example .env             # fill in endpoints only, never keys
az login                         # DefaultAzureCredential uses this session
```

**Identity provider** (Keycloak, local). Passwords come from Key Vault on first run:

```bash
uv run python -m scripts.keycloak_bootstrap up      # start, set passwords, verify tokens
uv run python -m scripts.keycloak_bootstrap verify  # re-check roles and audience
uv run python -m scripts.keycloak_bootstrap down    # stop (reset = also wipe its data)
```

Admin console: http://localhost:8080 (user `admin`, password in Key Vault secret
`keycloak-admin-password`). Test users: `tech.engineer`, `hr.officer`, `ceo` and
`platform.admin`. `up` also adds what is new in the realm file, so a deleted test user comes back.

**Index the corpus, ask a question, run the baseline:**

```bash
uv run python -m ingestion.indexer --recreate
uv run python -m query.pipeline "How many days of annual leave do I get?"
uv run python -m eval.baseline   # results in eval/results/, per-query logs in eval/runs/
```

**Run the web app** (Keycloak and the gateway running; Node.js 26+):

```bash
uv run uvicorn gateway.app:app --port 8000      # terminal 1
cd frontend && npm install && npm run dev       # terminal 2, then open http://localhost:5173
```

You sign in on Keycloak's own page (authorization code + PKCE; the app never sees the
password) as `tech.engineer`, `hr.officer`, `ceo` or `platform.admin`. Copy a password to the clipboard with
`uv run python -m scripts.keycloak_bootstrap password hr.officer`. It does not change between
runs, so for these local test accounts you can let your browser save it.

Pages: **Ask** (answers with clickable citations and their sources; blocked requests
shown as such), **Upload** (only collections your roles allow; shows added vs held for
review), the **administration pages** (Overview, Review, Published uploads, Users, Activity; only with the
`ADMIN` permission: inspect quarantined documents
and accept or reject them, list uploads, create, change, quarantine or delete users, read the
activity log) and **Your access** (your verified roles, what they allow, and which protections are
on). Light and dark mode. The frontend is a convenience: every rule is enforced by the
gateway, not the UI. Tests: `npm test`.

**Run the gateway** (needs Keycloak running):

```bash
uv run uvicorn gateway.app:app --port 8000
TOKEN=$(uv run python -c "from scripts.keycloak_bootstrap import user_token; print(user_token('hr.officer'))")
curl -s localhost:8000/ask -H "Authorization: Bearer $TOKEN" \
     -H 'content-type: application/json' -d '{"question": "What are the 2026 salary bands?"}'
```

`POST /ask {question}` and `POST /documents {collection, title, content}`. Bodies cannot
carry roles or ACLs (extra fields are rejected); identity comes only from the token.

`/admin/audit`, `/admin/uploads`, `/admin/quarantine` (and its `/document` and `/decision`) need
the `ADMIN` permission. `ADMIN` is not a data role: it never makes a document searchable.
Administrators cannot decide on their own uploads, and every inspection and decision is audited.
`/admin/users` manages Keycloak accounts: new and restored users get a one-time password, and
quarantining a user disables the account and stops tokens already issued at once. Administrators
cannot act on their own account. They can create an account that reads restricted documents; this
is recorded in the activity log, not prevented.

**Tests:**

```bash
uv run pytest            # unit + security tests, no Azure needed (what CI runs)
uv run pytest -m azure   # live smoke and end-to-end tests against Azure
```

## Azure resources

One resource group, with a budget alert on the $100 student credit.

| Resource | Tier | `.env` variable |
|---|---|---|
| Foundry project with `gpt-4.1-mini` and `text-embedding-3-small` | pay-per-token | `FOUNDRY_PROJECT_ENDPOINT`, `AZURE_OPENAI_ENDPOINT`, `CHAT_DEPLOYMENT`, `EMBEDDING_DEPLOYMENT` |
| Azure AI Search | Free | `SEARCH_ENDPOINT` |
| Content Safety (Sweden Central: Prompt Shields + groundedness) | Free (F0), 5,000 text records/month | `CONTENT_SAFETY_ENDPOINT` |
| Key Vault (RBAC permission model) | Standard | `KEY_VAULT_URL` |

Roles each teammate needs: **Foundry User** (models), **Key Vault Secrets User**
(Secrets Officer for whoever creates secrets), **Cognitive Services User** (Content Safety).
The Search keys are read from Key Vault, so Search itself needs no role assignment.

## Documented deviations

Both are recorded in [CLAUDE.md](CLAUDE.md) and will be discussed in the report.

- **Keycloak instead of Entra ID for end users.** The university tenant blocks app
  registrations and tenant creation, so app roles and test users live in a local Keycloak
  realm. Token validation in the gateway is the same standard OIDC/JWKS flow.
- **Azure AI Search uses keys, from Key Vault.** The tenant has disabled the Search service
  principal (`AADSTS500014`), so Entra tokens for Search cannot be issued. The admin and
  read-only query keys live only in Key Vault and are fetched at runtime; retrieval uses
  the read-only key. Only `common/azure_clients.py` may build a key credential, which a
  security test enforces.

## Repository layout

```
common/      config (.env + ablation flag A–E), roles, Azure clients, Content Safety, embeddings, telemetry
infra/       Keycloak docker compose + realm file (roles, clients, test users, no passwords)
scripts/     Keycloak bootstrap, Search key import, quarantine review (list/show/release/reject)
frontend/    React + TypeScript web app (Vite, keycloak-js with PKCE): Ask, Upload, administration, Your access
gateway/     FastAPI app, JWT verification, rate limiter, audit log, CORS for the frontend
ingestion/   chunking, server-side ACLs, index schema, indexer, Shields, Sentinel agent, human review of quarantine
query/       Orchestrator agent, retrieval tool, answer step, Critic agent, pipeline
redteam/     red-team agent + dataset builder (poisoning, injection, leakage, benign)
eval/        corpus, restricted facts, attack datasets, harness, metrics, filter-recall
tests/       unit/, security/, smoke/ (live Azure, marker `azure`)
```

Project rules, architecture decisions and the build order: [CLAUDE.md](CLAUDE.md).
