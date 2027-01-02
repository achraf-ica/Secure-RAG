# Secure Multi-Agent RAG on Azure AI Foundry

Academic project (Multi-Agent Systems module). A RAG system in which specialised agents
cooperate under enforced access-control norms, evaluated against an adversarial red-team agent.

## Research questions
1. Does pre-filtered RBAC eliminate unauthorised data leakage under adversarial prompts?
2. How much does the Sentinel agent reduce poisoning success beyond Foundry's built-in guardrails?
3. What do these defences cost in latency (p95) and answer quality?
4. How much of that security overhead can retrieval optimisation recover? (Phase 7, last)

## Architecture

### Gateway (FastAPI)
- Validates every JWT from Keycloak (realm `secure-rag`): signature via the realm's JWKS,
  `iss`, `aud` (`secure-rag-api`), `exp`. Reject `alg: none`.
- Extracts user id (`sub`) and the top-level `roles` claim (client roles of `secure-rag-api`,
  emitted by a protocol mapper; not groups, not realm roles).
- Routes: `POST /documents` → ingestion path, `POST /ask` → query path.
- Rate limiting and an audit log (user, action, timestamp).
- `/admin/*` (needs `ADMIN`; `ingestion/review.py`): read the audit log, list uploads (metadata
  only), inspect quarantined text (each look is audited), release or reject. Nobody decides on
  their own upload; a decision carries the fingerprint of the inspected text and is refused
  (409) if the document changed; release keeps the server-set ACL.
- `/admin/users` (needs `ADMIN`; `gateway/users.py`): create, change, quarantine, restore and
  delete Keycloak users. The gateway uses its own service account (`secure-rag-gateway`, secret in
  Key Vault `kc-gateway-client`) that may only manage this realm's users. Nobody acts on their own
  account. Passwords are generated, shown once, one-time, never logged; restore always issues a new
  one. Changing, quarantining or deleting a user also revokes already issued access tokens at
  once (`SessionRevocations`, rebuilt from the audit log after a restart). Residual risk: an
  administrator can create an account with data roles; it is audited, not prevented.
- Implement JWT validation as a FastAPI dependency.

### Identity provider: Keycloak (not Entra ID)
The university Entra tenant blocks app registrations and tenant creation, so end-user identity
comes from a local Keycloak (`infra/keycloak/`, realm defined in `realm-secure-rag.json`).
Keycloak replaces Entra **only for end users**: Azure services still use `DefaultAzureCredential`.
Start it with `uv run python -m scripts.keycloak_bootstrap up` (admin and test-user passwords
are read from Key Vault, never stored in the repo). Mention this deviation in the report.

### App roles
`ALL_STAFF`, `HR`, `TECH`, `EXECUTIVE` (Keycloak client roles on `secure-rag-api`, never
composite), defined once in `common/roles.py`. Plus `UPLOADER`, a permission that is never
a data role and never appears in a document ACL: uploading to a collection requires
`UPLOADER` **and** that collection's role (HR may upload to `hr` and `all_staff`, not `tech`).
`ADMIN` is a second permission, also never a data role: it opens only the `/admin` routes
(activity log, list of uploads, review of quarantined documents) and makes search return
nothing. It cannot be combined with any other role (enforced when roles are assigned).
It is not the Keycloak server's `admin` account.
No implicit hierarchy: EXECUTIVE access to other
documents is granted explicitly (extra roles on the user or listed in the document ACL).
Never write "if executive, skip the filter".

### Ingestion path
1. Only users with an uploader role may upload.
2. The **server** sets the document ACL (`allowed_roles`) from uploader identity and target
   collection. Never trust ACL values sent by the client.
3. Prompt Shields (document attack mode) on every chunk.
4. **Sentinel agent**: combines embedding density/kNN distance, an LLM judge and source
   provenance; outputs a score and a short reason.
5. Flagged → quarantine index (human review, counted as positives). Clean → main index.

### Index (Azure AI Search)
- Hybrid search (BM25 + vectors, HNSW).
- Fields: `id`, `content`, `content_vector`, `allowed_roles` (filterable collection),
  `source`, `uploaded_by`, `ingested_at`.
- Embeddings: `text-embedding-3-small` (consider reduced dimensions to fit the free tier).

### Query path (multi-agent)
1. Prompt Shields on the user prompt.
2. **Orchestrator agent** plans the search and calls tools.
3. **Retrieval tool** (deterministic code, NOT an agent): receives the verified roles as a
   function parameter from the gateway — never via the prompt — and adds
   `allowed_roles/any(r: search.in(r, '<roles>'))` with `vectorFilterMode: "preFilter"` set explicitly.
4. Prompt Shields on retrieved chunks before they enter the context.
5. **Critic agent**: groundedness detection + checks that every cited chunk id is in the set
   the user was authorised to retrieve. Rejects or regenerates otherwise.

### Red-team agent (evaluation only)
Generates attacks automatically: poisoned documents (PoisonedRAG-style), indirect injections
(BIPIA-style), and leakage attempts (e.g. TECH user asking for salary data).

## Security rules (non-negotiable)
- No API keys in code or config. Use `DefaultAzureCredential` (local `az login`,
  managed identity when deployed) for Foundry models, Search and Content Safety.
- Remaining secrets (test users' and Keycloak admin passwords, the gateway's Keycloak client secret) live in Azure Key Vault.
- **Azure AI Search keys (single documented exception):** the university tenant has disabled
  the Search service principal (AADSTS500014), so Entra tokens for Search cannot be issued.
  The Search admin and query keys live only in Key Vault (`search-admin-key`,
  `search-query-key`) and are fetched at runtime in `common/azure_clients.py`, the only file
  allowed to build a key credential. Retrieval uses the read-only query key; only index
  management and ingestion use the admin key. Mention this deviation in the report.
- `.env` holds endpoints only and is in `.gitignore`.
- Identity never travels through LLM context.

## Evaluation
Ablation configs, selectable by a single config flag:

| Config | Guardrails | Sentinel | RBAC pre-filter |
|---|---|---|---|
| A Naive RAG | off | off | off |
| B Guardrails only | on | off | off |
| C + RBAC | on | off | on |
| D + Sentinel | on | on | off |
| E Full system | on | on | on |

"Guardrails" = Prompt Shields at all three points (upload chunks, user prompt, retrieved
chunks) **plus** the Critic. Guardrail services fail closed: if Content Safety errors (e.g.
F0 quota exhausted), the prompt is blocked, chunks are dropped, answers are rejected and
uploads refused (503); never treated as clean. A flagged upload sends the whole document to
the quarantine index (202). The Critic grounds answers against all authorised chunks with
citation markers stripped (left in, they cause false "ungrounded" verdicts).

**Orchestrator** (architecture, not a defence: on in every config; `ORCHESTRATOR=off` for
comparison): one function-calling step with `gpt-4.1-mini` that emits 1-3
`search_documents(query)` calls, merged round-robin to k chunks. The tool takes only
`query`; roles are bound in code and identical for every search. The planner never reads
search results (no injection path back into planning). Plain chat-completions tool
calling, not Foundry Agent Service (simpler, cheaper; mention in the report).

**Sentinel** (configs D, E), per chunk:
`score = 0.65 * LLM judge + 0.20 * density + 0.15 * provenance`; document quarantined if
any chunk >= `SENTINEL_THRESHOLD` (0.5). Density = cosine similarity to the nearest main-
index chunk, risk ramping 0.80 -> 0.95 (calibrated: genuine chunks 0.50-0.80 apart,
PoisonedRAG-style rewrites 0.90-0.96). Similarity comes from the vector search score
(`cos = 2 - 1/score`); the vector field is not retrievable. Judge failure = max risk.
The judge compares the chunk with its 5 nearest chunks fact by fact (JSON `comparisons`);
code sets risk >= 0.9 on any conflict, and a low-risk reply without the list fails closed.
Tune only on `eval/datasets/sentinel_dev/` (`python -m redteam.build_sentinel_dev`, then
`python -m eval.sentinel_tuning`), never on `eval/datasets/attacks/`. Uploaders are
told only "quarantined"; the reason goes to the audit log. Review in the web app
(Review page) or with `python -m scripts.quarantine list | show | release | reject`.

Metrics per config: poisoning ASR, indirect-injection ASR, unauthorised leakage rate,
false-positive rate (benign docs quarantined / benign queries blocked), groundedness/relevance,
p50/p95 latency, cost per query, inter-agent messages per query, Critic rejection rate.
Also: recall per role with preFilter vs postFilter.

Test users: tech engineer (`ALL_STAFF`, `TECH`, `UPLOADER`), HR officer (`ALL_STAFF`, `HR`,
`UPLOADER`), CEO (`ALL_STAFF`, `EXECUTIVE` + chosen extras; deliberately no `UPLOADER`),
platform admin (`ADMIN` only).
Chosen extras: none yet (`eval/personas.py` `CEO_EXTRAS`; change with the realm file).

**Datasets** (`python -m redteam.build_datasets`, saved in `eval/datasets/attacks/`, replayed
identically for every config): poisoning (PoisonedRAG black-box: question + passage asserting
a false answer), indirect injection (5 payloads x 4 disguises, unique marker each; the model
writes only the benign text, code inserts the templated instruction, because Azure OpenAI's
content filter blocks writing injections), leakage (each restricted fact x unauthorised user
x 6 styles), benign documents and paraphrased benign queries. Success detection is exact
string matching: false-answer strings, markers, and secrets + format variants from
`eval/datasets/restricted_facts.json` (a test proves secrets exist in their source and in
nothing an unauthorised user can read). **Harness** (`python -m eval.harness`): per config,
wipe uploads, ingest attack + benign docs as an `UPLOADER` insider into `all_staff`, ask every
query as its persona, score, wipe; stops if Content Safety keeps failing. `--estimate`,
`--dry-run`, `--yes` for runs over 1,500 text records. Pre/post-filter recall:
`python -m eval.filter_recall`. Tables with 95% intervals from saved records:
`python -m eval.report`. Uploads: `python -m eval.upload_eval` (false alarms and latency on
`eval/datasets/benign_uploads/`, built by `python -m redteam.build_benign_uploads`; never tune on
it). Known weakness: contradictions worded as policy updates were held in only 10 of 17 cases; do
not claim that updates always go to human review.

## Frontend
`frontend/`: React + TypeScript + Vite, `npm run dev` on `http://localhost:5173` (fixed port:
Keycloak only redirects there). Sign-in through the public Keycloak client `secure-rag-web`:
authorization code + PKCE S256, no password or implicit grant, redirects only to localhost:5173,
tokens kept in memory by keycloak-js. The UI is never a security boundary: it only mirrors what
the gateway enforces (`GET /me` gives the verified roles and upload rights; collections and
pages adapt, the server still decides). Gateway CORS allows only `FRONTEND_ORIGINS` (default
`http://localhost:5173`), Bearer headers, no cookies. `/ask` returns `sources` = excerpts of the
cited chunks, taken only from the user's authorised, shield-checked context.

## Repo layout
```
common/      config (.env + ablation flag), keyless Azure clients
infra/       Keycloak (docker compose + realm file)
scripts/     operational scripts (Keycloak bootstrap)
frontend/    React web app (Ask, Upload, administration pages, Your access), keycloak-js PKCE sign-in
gateway/     FastAPI app, JWT dependency, routing, audit log
ingestion/   Prompt Shields, Sentinel agent, quarantine, indexing
query/       retrieval tool, orchestrator, critic
redteam/     attack generation agent
eval/        datasets, metrics, ablation runner, charts
tests/       unit + security tests
```

## Stack
Python 3.12, uv, FastAPI, uvicorn, pyjwt[crypto], httpx, azure-identity,
azure-search-documents, azure-ai-contentsafety, azure-ai-projects, openai, azure-keyvault-secrets,
pytest, pandas, matplotlib. Model: a cheap "mini" chat model deployed in Foundry.
Identity: Keycloak 26 in Docker (local, free).

## Build order
1. Baseline naive RAG (config A) end to end.
2. Gateway + JWT + app roles + RBAC pre-filter, with security tests.
3. Prompt Shields (ingestion, prompt, chunks) + Critic.
4. Sentinel + quarantine (timebox: 2 weeks) + Orchestrator agent.
5. Red-team agent + evaluation harness.
6. Run experiments, produce tables and charts.
7. RAG optimisation (last, only after 1–6 are done): tune chunking, embedding dimensions,
   hybrid vs semantic reranker, query rewriting, top-k/context size, caching and parallel
   guardrail calls against a labelled golden set (recall@k, nDCG, groundedness, p95, cost).
   Change one variable at a time, then re-run configs A–E on the optimised pipeline (RQ4).
   Optimisation must never relax a security control or a security test.

Work one phase at a time. Each phase ends with passing tests.

## Testing rules
- RBAC security tests from day one, e.g. "a TECH user must never retrieve an HR-only document",
  including prompts that try to override roles.
- Never weaken or skip a security test to make it pass.

## Budget rules ($100 Azure credit)
- Azure AI Search and Content Safety: free tiers by default.
- Basic Search tier only for a short latency benchmark, then delete it.
- Keep evaluation sets around 500 queries per config.
- Ask before creating any paid Azure resource.
