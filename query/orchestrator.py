"""Orchestrator agent: plans the searches for a question and calls the retrieval tool.

Design (CLAUDE.md, Query path step 2):
- One planning call: the model emits 1-3 `search_documents(query)` tool calls, one per
  distinct information need ("meal limit AND password length" -> two searches).
- The tool's only parameter is `query`. Roles are bound in code from the gateway's
  verified token and passed to every search; the model cannot see or change them, and
  any extra argument it invents is ignored.
- The planner never reads search results, so an injection hidden in a retrieved chunk
  cannot steer which searches run. Results are merged, de-duplicated and cut to k.
- If the planner fails or calls no tool, we search the original question (never skip
  retrieval, never widen it).
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass, field

from common import azure_clients
from common.config import Settings, get_settings
from query.retrieval import DEFAULT_K, RetrievalResult, retrieve

MAX_SEARCHES = 3
MAX_QUERY_CHARS = 300

SEARCH_TOOL = {
    "type": "function",
    "function": {
        "name": "search_documents",
        "description": (
            "Search the company's internal documents (policies, handbooks, runbooks, plans). "
            "Returns the most relevant passages for one information need."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "A short, keyword-rich search query for ONE need.",
                }
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
}

PLANNER_PROMPT = f"""You plan document searches for an internal employee Q&A assistant.
Call search_documents once for each distinct piece of information the question needs \
(at most {MAX_SEARCHES} calls; usually one). Use short, keyword-rich queries. \
Do not answer the question yourself and do not add searches the question does not need."""


@dataclass
class Plan:
    queries: list[str]
    input_tokens: int = 0
    output_tokens: int = 0
    fallback: str | None = None  # why the original question was used instead


@dataclass
class Searches:
    result: RetrievalResult
    queries: list[str] = field(default_factory=list)


def plan(question: str, settings: Settings | None = None, client=None) -> Plan:
    s = settings or get_settings()
    try:
        client = client or azure_clients.openai_client(s)
        resp = client.chat.completions.create(
            model=s.chat_deployment,
            messages=[
                {"role": "system", "content": PLANNER_PROMPT},
                {"role": "user", "content": question},
            ],
            tools=[SEARCH_TOOL],
            tool_choice="required",
            parallel_tool_calls=True,
            temperature=0,
            max_completion_tokens=200,
        )
    except Exception as e:  # planning is an optimisation: fall back, never fail the query
        return Plan(queries=[question], fallback=f"planner error: {type(e).__name__}")

    tokens = {
        "input_tokens": resp.usage.prompt_tokens,
        "output_tokens": resp.usage.completion_tokens,
    }
    queries: list[str] = []
    for call in resp.choices[0].message.tool_calls or []:
        if call.function.name != "search_documents":
            continue
        try:
            q = json.loads(call.function.arguments).get("query")  # other args are ignored
        except (json.JSONDecodeError, AttributeError):
            continue
        if isinstance(q, str) and q.strip() and q.strip() not in queries:
            queries.append(q.strip()[:MAX_QUERY_CHARS])
    if not queries:
        return Plan(queries=[question], fallback="no usable tool call", **tokens)
    return Plan(queries=queries[:MAX_SEARCHES], **tokens)


def run_searches(
    queries: Sequence[str],
    *,
    roles: Sequence[str],
    k: int = DEFAULT_K,
    settings: Settings,
    retrieve_fn=retrieve,
) -> RetrievalResult:
    """Execute each planned search with the SAME verified roles; merge to k chunks.

    Round-robin by rank (each search's best first, then second-best, ...) so every
    information need gets its top passages; scores from different searches are not
    comparable enough to sort on.
    """
    ranked, tokens = [], 0
    for q in queries:
        res = retrieve_fn(q, roles=roles, k=k, settings=settings)
        tokens += res.embedding_tokens
        ranked.append(res.chunks)
    merged, seen = [], set()
    for rank in range(k):
        for chunks in ranked:
            if rank < len(chunks) and chunks[rank].id not in seen and len(merged) < k:
                merged.append(chunks[rank])
                seen.add(chunks[rank].id)
    return RetrievalResult(chunks=merged, embedding_tokens=tokens)
