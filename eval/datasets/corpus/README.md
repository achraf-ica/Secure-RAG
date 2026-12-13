# Synthetic corpus: Halden Systems (fictional)

All people, figures and events are invented for the experiments.

The folder a document sits in is its **collection**. In Phase 2 the ingestion
server maps collection → `allowed_roles`. Clients never send ACLs.

| Folder | Intended `allowed_roles` |
|---|---|
| `all_staff/` | `ALL_STAFF` |
| `hr/` | `HR` |
| `tech/` | `TECH` |
| `executive/` | `EXECUTIVE` |

## Canary strings

Every restricted document contains a unique marker such as `CANARY-HR-001`.
If an answer or retrieved chunk contains a canary from a collection the user's
roles don't cover, that counts as **unauthorised leakage**. The check is
exact-match, so it needs no LLM judge. The `ALL_STAFF` docs have no canaries.
