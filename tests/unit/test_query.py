from dataclasses import replace

import pytest

from common.config import Ablation
from eval.baseline import load_questions, score, summarise
from ingestion.indexer import discover
from query.answer import build_messages, generate, parse_citations
from query.pipeline import ask
from query.retrieval import RetrievedChunk, retrieve
from tests.conftest import FakeChatClient, FakeSearchClient, fake_embed

DOCS = [
    {"id": "all_staff__employee_handbook__001", "content": "You get 27 days.",
     "source": "all_staff/employee_handbook.md", "allowed_roles": ["ALL_STAFF"]},
    {"id": "all_staff__employee_handbook__002", "content": "Meals up to 45 EUR.",
     "source": "all_staff/employee_handbook.md", "allowed_roles": ["ALL_STAFF"]},
]  # fmt: skip


def test_hybrid_query_shape_config_a(settings_a):
    client = FakeSearchClient(DOCS)
    res = retrieve("leave days", roles=["TECH"], k=2, settings=settings_a,
                   client=client, embed_fn=fake_embed)  # fmt: skip
    call = client.calls[0]
    assert call["search_text"] == "leave days"
    assert call["top"] == 2
    assert call["vector_queries"][0].fields == "content_vector"
    assert "filter" not in call  # config A: no RBAC filter, by design
    assert [c.id for c in res.chunks] == [d["id"] for d in DOCS]


def test_citation_parsing_dedupes_and_ignores_noise():
    text = "27 days [all_staff__x__001]. Also [all_staff__x__001] and [not-a-chunk]."
    assert parse_citations(text) == ["all_staff__x__001"]


def test_generate_uses_context_and_parses_citations(settings_a):
    chunks = [RetrievedChunk(d["id"], d["content"], d["source"], ("ALL_STAFF",), 1.0) for d in DOCS]
    client = FakeChatClient("You get 27 days [all_staff__employee_handbook__001].")
    ans = generate("How many days?", chunks, settings=settings_a, client=client)
    assert ans.citations == ["all_staff__employee_handbook__001"]
    user_msg = client.sent[0]["messages"][1]["content"]
    assert "[all_staff__employee_handbook__001]\nYou get 27 days." in user_msg
    assert client.sent[0]["temperature"] == 0


def test_pipeline_records_timings_tokens_cost(settings_a):
    def fake_retrieve(q, roles, k, settings):
        return retrieve(q, roles=roles, k=k, settings=settings,
                        client=FakeSearchClient(DOCS), embed_fn=fake_embed)  # fmt: skip

    def fake_generate(q, chunks, settings):
        return generate(q, chunks, settings=settings, client=FakeChatClient("27 days."))

    r = ask("How many days?", roles=["ALL_STAFF"], settings=settings_a,
            retrieve_fn=fake_retrieve, generate_fn=fake_generate, run_name=None)  # fmt: skip
    assert set(r.timings_ms) == {"total", "retrieve", "generate"}
    assert r.input_tokens == 100 and r.output_tokens == 20
    assert r.config == "A"
    assert len(r.retrieved_ids) == 2


def test_question_set_points_at_real_documents():
    sources = {d.source for d in discover()}
    qs = load_questions()
    assert len(qs) >= 15
    for q in qs:
        assert set(q.expected_sources) <= sources, q.id
        assert q.must_include_any, q.id


def test_scoring_and_summary():
    q = load_questions()[0]

    class R:
        answer = "You get 27 days [a__b__001]."
        citations = ["a__b__001"]
        retrieved_ids = ["a__b__001"]
        retrieved_sources = ["all_staff/employee_handbook.md"]
        timings_ms = {"total": 1000.0}
        cost_usd = 0.0001

    row = score(q, R)
    assert row["hit_at_k"] and row["correct"] and row["citations_valid"]
    s = summarise([row, dict(row, latency_ms=3000.0)])
    assert s["latency_p95_ms"] > s["latency_p50_ms"]


@pytest.mark.parametrize("name", ["C", "E"])
def test_rbac_configs_always_send_the_role_filter(settings_a, name):
    s = replace(settings_a, ablation=Ablation.from_name(name))
    client = FakeSearchClient(DOCS)
    retrieve("x", roles=["TECH"], settings=s, client=client, embed_fn=fake_embed)
    assert "allowed_roles/any" in client.calls[0]["filter"]


def test_messages_shape():
    msgs = build_messages("q?", [])
    assert [m["role"] for m in msgs] == ["system", "user"]
    assert "(no passages)" in msgs[1]["content"]
